"""Сага видачі наряду: усі переходи з docs/assignment-service.md, розділ 2 (K6, K9)."""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from app.models import RequestCancelled
from app.saga import SagaConfig, request_cancelled
from tests.svc.helpers import CID, SLOT


def parse(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def state(svc, request_id):
    a = await svc.row(request_id)
    return a["state"], a["slot_state"], a["materials_state"]


# ── основний шлях ────────────────────────────────────────────────────────────


async def test_slot_reserved_asks_for_materials(svc):
    master = await svc.add_master()
    request_id = await svc.create_request()
    await svc.reserve_slot(request_id, master)
    a = await svc.row(request_id)
    assert await state(svc, request_id) == ("SLOT_RESERVED", "reserved", "requested")
    assert (a["master_id"], a["slot_from"]) == (master, parse(SLOT["from"]))
    assert await svc.sent("reserve.materials") == [{
        "assignment_id": str(a["id"]), "attempt": 1, "request_id": str(request_id),
        "work_type": "electrical", "items": None,
    }]


async def test_materials_reserved_issues_the_order(svc):
    request_id, master = await svc.issued()
    a = await svc.row(request_id)
    assert await state(svc, request_id) == ("ISSUED", "reserved", "reserved")
    [order] = await svc.sent("order.issued")
    assert order["master"] == {"master_id": str(master), "full_name": "Петро Майстер", "phone": "+380501112233"}
    assert order["slot"] == SLOT
    assert (order["assignment_id"], order["attempt"], order["request_id"]) == (str(a["id"]), 1, str(request_id))
    deadline = parse(order["confirm_deadline"])
    assert abs(deadline - (datetime.now(timezone.utc) + timedelta(seconds=900))) < timedelta(seconds=30)
    timeout = await svc.pool.fetchrow("SELECT attempt, status, fire_at FROM scheduled_timeout")
    assert (timeout["attempt"], timeout["status"]) == (1, "pending")
    assert abs(timeout["fire_at"] - deadline) < timedelta(seconds=2)


async def test_master_accepts_own_order(svc):
    request_id, master = await svc.issued()
    a = await svc.row(request_id)
    r = await svc.call("POST", f"/assignments/{a['id']}/accept", "master", master)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "ACCEPTED"
    [event] = await svc.sent("assignment.accepted")
    assert (event["assignment_id"], event["attempt"], event["request_id"], event["master_id"]) == (
        str(a["id"]), 1, str(request_id), str(master))
    assert parse(event["accepted_at"])
    assert await svc.pool.fetchval("SELECT status FROM scheduled_timeout") == "cancelled"


async def test_process_messages_keep_the_request_correlation_id(svc):
    # Майстер приймає наряд власним HTTP-запитом з іншим correlation ID —
    # подія однаково належить процесу заявки.
    request_id, master = await svc.issued()
    a = await svc.row(request_id)
    await svc.call("POST", f"/assignments/{a['id']}/accept", "master", master)
    cids = {str(r["correlation_id"]) for r in await svc.pool.fetch("SELECT correlation_id FROM outbox")}
    assert cids == {CID}


# ── відмови ресурсів ─────────────────────────────────────────────────────────


async def test_no_free_slot_goes_to_dispatcher(svc):
    await svc.add_master()
    request_id = await svc.create_request()
    a = await svc.row(request_id)
    await svc.deliver("slot.reservation_failed", {**svc.ids(a), "reason": "no_free_slot"})
    a = await svc.row(request_id)
    assert (a["state"], a["failure_reason"], a["slot_state"]) == ("FAILED", "no_free_slot", "none")
    assert (await svc.sent("assignment.failed"))[0]["reason"] == "no_free_slot"
    assert await svc.pool.fetchval("SELECT reason FROM queue_item") == "no_free_slot"


async def test_no_materials_releases_slot_then_fails(svc):
    master = await svc.add_master()
    request_id = await svc.create_request()
    await svc.reserve_slot(request_id, master)
    a = await svc.row(request_id)
    await svc.deliver("materials.reservation_failed", {
        **svc.ids(a), "reason": "insufficient_stock",
        "missing": [{"material_id": str(uuid.uuid4()), "requested": 2, "available": 0}],
    })
    assert await state(svc, request_id) == ("COMPENSATING", "releasing", "none")
    assert await svc.sent("release.slot") == [{"assignment_id": str(a["id"]), "attempt": 1}]
    assert await svc.sent("assignment.failed") == []  # лише після підтвердження звільнення
    await svc.released(request_id, "slot")
    a = await svc.row(request_id)
    assert (a["state"], a["failure_reason"], a["slot_state"]) == ("FAILED", "insufficient_stock", "released")
    assert (await svc.sent("assignment.failed"))[0]["reason"] == "insufficient_stock"


# ── відмова майстра й новий підбір ───────────────────────────────────────────


async def test_reject_releases_both_and_retries_without_that_master(svc):
    first = await svc.add_master()
    second = await svc.add_master()
    request_id = await svc.create_request()
    await svc.reserve_slot(request_id, first)
    await svc.reserve_materials(request_id)
    a = await svc.row(request_id)

    r = await svc.call("POST", f"/assignments/{a['id']}/reject", "master", first, json={"reason": "Захворів"})
    assert r.status_code == 200, r.text
    assert await state(svc, request_id) == ("COMPENSATING", "releasing", "releasing")
    [event] = await svc.sent("assignment.rejected")
    assert (event["master_id"], event["reason"], event["attempt"]) == (str(first), "Захворів", 1)
    assert parse(event["occurred_at"])
    assert await svc.sent("release.slot") == [{"assignment_id": str(a["id"]), "attempt": 1}]
    assert await svc.sent("release.materials") == [{"assignment_id": str(a["id"]), "attempt": 1}]
    assert await svc.pool.fetchval("SELECT status FROM scheduled_timeout") == "cancelled"

    await svc.released(request_id, "slot")
    assert await state(svc, request_id) == ("COMPENSATING", "released", "releasing")
    assert len(await svc.sent("reserve.slot")) == 1  # новий підбір — лише після обох звільнень

    await svc.released(request_id, "materials")
    a = await svc.row(request_id)
    assert (a["state"], a["attempt"], a["master_id"], a["slot_state"], a["materials_state"]) == (
        "PENDING", 2, None, "requested", "none")
    retry = (await svc.sent("reserve.slot"))[-1]
    assert (retry["attempt"], retry["candidates"]) == (2, [str(second)])


async def test_reject_with_nobody_left_goes_to_dispatcher(svc):
    request_id, master = await svc.issued()
    a = await svc.row(request_id)
    await svc.call("POST", f"/assignments/{a['id']}/reject", "master", master, json={"reason": "Не встигаю"})
    await svc.released(request_id, "slot")
    await svc.released(request_id, "materials")
    a = await svc.row(request_id)
    assert (a["state"], a["failure_reason"], a["attempt"]) == ("FAILED", "no_candidates", 1)
    assert (await svc.sent("assignment.failed"))[0]["attempts"] == 1


async def test_attempts_are_limited(make_service):
    svc = await make_service(SagaConfig(max_attempts=2, confirm_timeout_seconds=900))
    masters = [await svc.add_master() for _ in range(3)]
    request_id = await svc.create_request()
    for attempt in (1, 2):
        master = masters[attempt - 1]
        await svc.reserve_slot(request_id, master)
        await svc.reserve_materials(request_id)
        a = await svc.row(request_id)
        assert a["attempt"] == attempt
        await svc.call("POST", f"/assignments/{a['id']}/reject", "master", master, json={"reason": "ні"})
        await svc.released(request_id, "slot")
        await svc.released(request_id, "materials")
    a = await svc.row(request_id)
    assert (a["state"], a["failure_reason"], a["attempt"]) == ("FAILED", "attempts_exhausted", 2)
    assert (await svc.sent("assignment.failed"))[0] == {
        "assignment_id": str(a["id"]), "request_id": str(request_id), "attempts": 2, "reason": "attempts_exhausted"}


# ── скасування заявки ────────────────────────────────────────────────────────


def cancelled(request_id):
    return {"request_id": str(request_id), "cancelled_by": "client", "cancelled_at": "2026-11-30T13:00:00Z"}


async def test_cancel_while_slot_is_only_requested_still_releases_it(svc):
    master = await svc.add_master()
    request_id = await svc.create_request()
    a = await svc.row(request_id)
    await svc.deliver("request.cancelled", cancelled(request_id))
    assert await state(svc, request_id) == ("COMPENSATING", "releasing", "none")
    assert await svc.sent("release.slot") == [{"assignment_id": str(a["id"]), "attempt": 1}]
    # Запізніла відповідь на reserve.slot нічого не запускає.
    await svc.deliver("slot.reserved", {
        **svc.ids(a), "master_id": str(master), "slot_id": str(uuid.uuid4()), "slot": SLOT})
    assert await svc.sent("reserve.materials") == []
    await svc.released(request_id, "slot")
    assert await state(svc, request_id) == ("CANCELLED", "released", "none")
    assert await svc.sent("assignment.failed") == []


async def test_cancel_issued_order_releases_everything(svc):
    request_id, _ = await svc.issued()
    await svc.deliver("request.cancelled", cancelled(request_id))
    assert await state(svc, request_id) == ("COMPENSATING", "releasing", "releasing")
    assert await svc.pool.fetchval("SELECT status FROM scheduled_timeout") == "cancelled"
    await svc.released(request_id, "materials")
    await svc.released(request_id, "slot")
    assert await state(svc, request_id) == ("CANCELLED", "released", "released")


async def test_cancel_accepted_order(svc):
    request_id, master = await svc.issued()
    a = await svc.row(request_id)
    await svc.call("POST", f"/assignments/{a['id']}/accept", "master", master)
    await svc.deliver("request.cancelled", cancelled(request_id))
    await svc.released(request_id, "slot")
    await svc.released(request_id, "materials")
    assert (await svc.row(request_id))["state"] == "CANCELLED"


async def test_cancel_failed_request_leaves_the_queue(svc):
    request_id = await svc.create_request()  # майстрів немає → FAILED
    await svc.deliver("request.cancelled", cancelled(request_id))
    assert (await svc.row(request_id))["state"] == "CANCELLED"
    assert await svc.pool.fetchval("SELECT resolved_at IS NOT NULL FROM queue_item") is True


async def test_cancel_during_retry_compensation_wins(svc):
    request_id, master = await svc.issued()
    await svc.add_master()  # є кому передати — але заявку скасовано
    a = await svc.row(request_id)
    await svc.call("POST", f"/assignments/{a['id']}/reject", "master", master, json={"reason": "ні"})
    await svc.deliver("request.cancelled", cancelled(request_id))
    await svc.released(request_id, "slot")
    await svc.released(request_id, "materials")
    assert (await svc.row(request_id))["state"] == "CANCELLED"
    assert len(await svc.sent("reserve.slot")) == 1


async def test_cancel_that_arrives_before_created_prevents_the_saga(svc):
    await svc.add_master()
    request_id = uuid.uuid4()
    assert (await svc.deliver("request.cancelled", cancelled(request_id))).status_code == 200
    await svc.create_request(request_id=str(request_id))
    assert await svc.row(request_id) is None
    assert await svc.sent("reserve.slot") == []


async def test_creation_waits_for_uncommitted_cancellation(svc):
    await svc.add_master()
    rid = uuid.uuid4()
    async with svc.pool.acquire() as conn:
        async with conn.transaction():
            await request_cancelled(conn, svc.app.state.saga_config, RequestCancelled(**cancelled(rid)))
            creating = asyncio.create_task(svc.create_request(request_id=str(rid)))
            # Дочекатися блокування другої транзакції або її помилкового завершення.
            async with asyncio.timeout(5):
                while not creating.done():
                    if await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM pg_stat_activity
                        WHERE datname=current_database() AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))"""):
                        break
                    await asyncio.sleep(0.01)
        await creating
    assert await svc.row(rid) is None
    assert await svc.sent("reserve.slot") == []


# ── запізнілі й повторні події ───────────────────────────────────────────────


async def test_event_of_another_attempt_is_ignored(svc):
    master = await svc.add_master()
    request_id = await svc.create_request()
    a = await svc.row(request_id)
    r = await svc.deliver("slot.reserved", {
        **svc.ids(a), "attempt": 7, "master_id": str(master), "slot_id": str(uuid.uuid4()), "slot": SLOT})
    assert r.status_code == 200
    assert (await svc.row(request_id))["state"] == "PENDING"
    assert await svc.pool.fetchval("SELECT count(*) FROM saga_step WHERE outcome = 'ignored'") == 1


async def test_event_in_wrong_state_is_ignored(svc):
    await svc.add_master()
    request_id = await svc.create_request()
    a = await svc.row(request_id)
    await svc.deliver("materials.reserved", {**svc.ids(a), "reservation_id": str(uuid.uuid4()), "items": []})
    assert (await svc.row(request_id))["state"] == "PENDING"
    assert await svc.sent("order.issued") == []


async def test_repeated_release_confirmation_is_harmless(svc):
    request_id, master = await svc.issued()
    await svc.add_master()
    a = await svc.row(request_id)
    await svc.call("POST", f"/assignments/{a['id']}/reject", "master", master, json={"reason": "ні"})
    old = {"assignment_id": str(a["id"]), "attempt": 1}
    await svc.deliver("slot.released", old)
    await svc.deliver("slot.released", old)
    await svc.deliver("materials.released", old)
    await svc.deliver("materials.released", old)  # уже йде спроба 2
    a = await svc.row(request_id)
    assert (a["state"], a["attempt"], a["slot_state"]) == ("PENDING", 2, "requested")
    assert len(await svc.sent("reserve.slot")) == 2


async def test_event_for_unknown_assignment_is_accepted_and_dropped(svc):
    r = await svc.deliver("slot.released", {"assignment_id": str(uuid.uuid4()), "attempt": 1})
    assert (r.status_code, r.json()) == (200, {"status": "processed"})


async def test_every_step_is_journaled(svc):
    request_id, master = await svc.issued()
    a = await svc.row(request_id)
    await svc.call("POST", f"/assignments/{a['id']}/accept", "master", master)
    steps = await svc.pool.fetch("SELECT step, outcome FROM saga_step WHERE assignment_id = $1 ORDER BY id", a["id"])
    assert [(s["step"], s["outcome"]) for s in steps] == [
        ("reserve_slot", "sent"), ("reserve_slot", "succeeded"),
        ("reserve_materials", "sent"), ("reserve_materials", "succeeded"),
        ("issue", "succeeded"), ("accept", "succeeded"),
    ]
