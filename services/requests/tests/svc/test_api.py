"""A2–A4: доступ, транзакційність і стійкість до повторів та порядку подій."""

import asyncio
from uuid import UUID, uuid4

import pytest


async def test_creation_history_privacy_and_normalization(svc):
    card = await svc.create()
    row = await svc.row(card["id"])
    assert row["address_key"] == "вул тестова 1"
    assert card["status"] == "new" and card["attempt"] == 0
    events = await svc.events()
    assert len(events) == 1 and events[0][0] == "request.created"
    assert not {"client_id", "contact_phone", "contact_name"} & events[0][1].keys()
    history = await svc.pool.fetchrow("SELECT * FROM request_history")
    assert history["from_status"] is None and history["reason"] == "created"
    assert history["correlation_id"] == row["correlation_id"]


@pytest.mark.parametrize("field,value", [("district", "bad"), ("work_type", "bad"), ("urgency", "bad"),
    ("address", "  "), ("description", "x" * 2001), ("contact_phone", ""),
    ("preferred_window", {"from": "2026-12-01T12:00:00Z", "to": "2026-12-01T08:00:00Z"}),
    ("preferred_window", {"from": "2026-12-01T08:00:00", "to": "2026-12-01T12:00:00"}),
    # Вікно довше за 14 діб: перебір слотів у Ресурсах блокував би сервіс.
    ("preferred_window", {"from": "2026-12-01T08:00:00Z", "to": "2026-12-15T08:00:01Z"})])
async def test_invalid_creation_no_effects(svc, field, value):
    original = await svc.create()
    original[field] = value
    response = await svc.client.post("/requests", json=original, headers=svc.auth())
    assert response.status_code == 422
    assert await svc.pool.fetchval("SELECT count(*) FROM request") == 1
    assert len(await svc.events()) == 1


async def test_window_of_exactly_14_days_is_accepted(svc):
    body = await svc.create()
    body["preferred_window"] = {"from": "2026-12-01T08:00:00Z", "to": "2026-12-15T08:00:00Z"}
    assert (await svc.client.post("/requests", json=body, headers=svc.auth())).status_code == 201


@pytest.mark.parametrize("role", ["dispatcher", "master"])
async def test_creation_and_my_require_client(svc, role):
    body = await svc.create()
    assert (await svc.client.post("/requests", json=body, headers=svc.auth(role))).status_code == 403
    assert (await svc.client.get("/requests/my", headers=svc.auth(role))).status_code == 403


async def test_reads_enforce_owner_and_active_master(svc):
    card = await svc.create()
    url = "/requests/" + card["id"]
    assert (await svc.client.get(url)).status_code == 401
    assert (await svc.client.get(url, headers=svc.auth(sub=uuid4()))).status_code == 403
    assert (await svc.client.get(url, headers=svc.auth("dispatcher"))).status_code == 200
    assert (await svc.client.get("/requests/my", headers=svc.auth(sub=uuid4()))).json() == []
    assert len((await svc.client.get("/requests/my", headers=svc.auth())).json()) == 1
    assert (await svc.deliver(card["id"], "order.issued")).status_code == 200
    assert (await svc.client.get(url, headers=svc.auth("master", svc.master))).json()["contact_phone"]
    assert (await svc.client.get(url, headers=svc.auth("master", uuid4()))).status_code == 403
    assert (await svc.client.post(url + "/cancel", headers=svc.auth())).status_code == 200
    assert (await svc.client.get(url, headers=svc.auth("master", svc.master))).status_code == 403


@pytest.mark.parametrize("finish", ["assignment.rejected", "assignment.expired"])
@pytest.mark.parametrize("order_first", [False, True])
async def test_finished_attempt_persisted_and_late_events_ignored(svc, finish, order_first):
    card = await svc.create()
    if order_first:
        await svc.deliver(card["id"], "order.issued")
    assert (await svc.deliver(card["id"], finish)).status_code == 200
    row = await svc.row(card["id"])
    assert row["status"] == "new" and row["attempt_finished"] and row["master_id"] is None
    for event in ("order.issued", "assignment.accepted", finish):
        assert (await svc.deliver(card["id"], event)).status_code == 200
        assert dict(await svc.row(card["id"])) == dict(row)
    assert (await svc.deliver(card["id"], "order.issued", 2)).status_code == 200
    row = await svc.row(card["id"])
    assert row["status"] == "assigned" and row["attempt"] == 2 and not row["attempt_finished"]


async def test_accept_before_order_and_late_rejection(svc):
    card = await svc.create()
    for event in ("assignment.accepted", "assignment.rejected", "assignment.expired", "order.issued"):
        assert (await svc.deliver(card["id"], event)).status_code == 200
        assert (await svc.row(card["id"]))["status"] == "in_progress"
    row = await svc.row(card["id"])
    assert row["master_id"] == svc.master and row["master_name"] == "Майстер" and row["slot_from"]
    assert row["order_received"] and not row["attempt_finished"]


async def test_duplicates_stale_mismatch_and_ignored_history(svc):
    card = await svc.create()
    message_id = uuid4()
    await svc.deliver(card["id"], "order.issued", 2, message_id)
    row = await svc.row(card["id"])
    await svc.deliver(card["id"], "order.issued", 2, message_id)
    assert await svc.pool.fetchval("SELECT count(*) FROM request_history") == 2
    for event, attempt, extra in [("order.issued", 2, {}), ("assignment.rejected", 1, {}),
        ("assignment.accepted", 2, {"master_id": str(uuid4())}),
        ("assignment.accepted", 2, {"assignment_id": str(uuid4())})]:
        assert (await svc.deliver(card["id"], event, attempt, **extra)).status_code == 200
        assert dict(await svc.row(card["id"])) == dict(row)
    assert await svc.pool.fetchval("SELECT count(*) FROM request_history WHERE reason='ignored'") == 4


async def test_failure_before_expiry_clears_the_previous_master(svc):
    rid = (await svc.create())["id"]
    for key in ("order.issued", "assignment.failed", "assignment.expired", "order.issued"):
        assert (await svc.deliver(rid, key)).status_code == 200
    row = await svc.row(rid)
    assert row["status"] == "new" and row["escalated"] and row["attempt_finished"]
    assert all(row[k] is None for k in ("master_id", "master_name", "master_phone", "slot_from", "slot_to"))


async def test_failed_then_new_attempt_clears_escalation(svc):
    card = await svc.create()
    await svc.deliver(card["id"], "assignment.rejected")
    await svc.deliver(card["id"], "assignment.failed", reason="attempts_exhausted")
    row = await svc.row(card["id"])
    assert row["escalated"] and row["attempt_finished"]
    await svc.deliver(card["id"], "order.issued", 2)
    row = await svc.row(card["id"])
    assert not row["escalated"] and row["escalation_reason"] is None


@pytest.mark.parametrize("terminal", ["close", "cancel"])
async def test_actions_and_terminal_states_emit_once_original_correlation(svc, terminal):
    card = await svc.create()
    await svc.deliver(card["id"], "assignment.accepted")
    auth = svc.auth("master", svc.master) if terminal == "close" else svc.auth("dispatcher")
    url = f"/requests/{card['id']}/{terminal}"
    response = await svc.client.post(url, headers=auth)
    assert response.status_code == 200, response.text
    row = await svc.row(card["id"])
    assert (await svc.client.post(url, headers=auth)).status_code == 409
    for event in ("order.issued", "assignment.accepted", "assignment.rejected", "assignment.failed"):
        assert (await svc.deliver(card["id"], event, 3)).status_code == 200
        assert dict(await svc.row(card["id"])) == dict(row)
    events = await svc.events()
    assert len(events) == 2 and events[-1][0] == ("request.closed" if terminal == "close" else "request.cancelled")
    assert await svc.pool.fetchval("SELECT count(DISTINCT correlation_id) FROM outbox") == 1


async def test_wrong_actor_and_client_cannot_cancel_in_progress(svc):
    card = await svc.create()
    url = "/requests/" + card["id"]
    assert (await svc.client.post(url + "/cancel", headers=svc.auth(sub=uuid4()))).status_code == 403
    assert (await svc.client.post(url + "/close", headers=svc.auth("master", uuid4()))).status_code == 403
    await svc.deliver(card["id"], "order.issued")
    assert (await svc.client.post(url + "/close", headers=svc.auth("master", svc.master))).status_code == 409
    await svc.deliver(card["id"], "assignment.accepted")
    assert (await svc.client.post(url + "/cancel", headers=svc.auth())).status_code == 409


async def test_malformed_event_rolls_back_deduplication_and_state(svc):
    card = await svc.create()
    before = dict(await svc.row(card["id"]))
    for extra in ({"attempt": 0}, {"master": {}}, {"slot": {"from": "bad", "to": "bad"}}):
        response = await svc.deliver(card["id"], "order.issued", **extra)
        assert response.status_code == 422, response.text
    assert await svc.pool.fetchval("SELECT count(*) FROM processed_message") == 0
    assert dict(await svc.row(card["id"])) == before


async def test_concurrent_closes_only_one_event(svc):
    card = await svc.create()
    await svc.deliver(card["id"], "assignment.accepted")
    responses = await asyncio.gather(*(svc.client.post(f"/requests/{card['id']}/close", headers=svc.auth("master", svc.master)) for _ in range(2)))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert [key for key, _ in await svc.events()].count("request.closed") == 1
