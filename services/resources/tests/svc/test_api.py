"""M2–M4: публічні права, резерви, компенсації та справжня конкуренція БД."""

import asyncio
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest


async def test_master_versions_and_full_snapshot_events(svc):
    key = await svc.master()
    r = await svc.client.patch("/masters/" + key, headers=svc.auth(), json={"active": False})
    assert r.status_code == 200 and r.json()["version"] == 3
    events = await svc.events("master.updated")
    assert [e["version"] for e in events] == [1, 2, 3]
    assert all({"master_id", "version", "full_name", "phone", "specializations", "districts", "active"} == e.keys() for e in events)
    rows = (await svc.client.get("/masters", headers=svc.auth())).json()
    assert len(rows[0]["schedule"]) == 7 and not rows[0]["active"]


@pytest.mark.parametrize("role", ["client", "master"])
async def test_catalog_roles(svc, role):
    for path in ("/masters", "/materials"):
        assert (await svc.client.get(path, headers=svc.auth(role))).status_code == 403
        assert (await svc.client.get(path)).status_code == 401


@pytest.mark.parametrize("body", [{}, {"phone": None}, {"full_name": " "}, {"districts": ["bad"]}, {"specializations": ["bad"]}])
async def test_invalid_master_patch(svc, body):
    key = await svc.master()
    assert (await svc.client.patch("/masters/" + key, headers=svc.auth(), json=body)).status_code == 422
    assert len(await svc.events("master.updated")) == 2


async def test_calendar_owner_access_and_interval(svc):
    key = await svc.master()
    body = svc.slot([key])
    assert (await svc.deliver("reserve.slot", body)).status_code == 200
    path = f"/masters/{key}/calendar?from=2026-12-01T00:00:00Z&to=2026-12-02T00:00:00Z"
    r = await svc.client.get(path, headers=svc.auth("master", UUID(key)))
    assert r.status_code == 200 and len(r.json()["bookings"]) == 1
    assert (await svc.client.get(path, headers=svc.auth("master"))).status_code == 403
    assert (await svc.client.get(path, headers=svc.auth("client"))).status_code == 403


async def test_slot_selects_earliest_master_and_repeats_same_booking(svc):
    first, second = await svc.master(start="10:00"), await svc.master(start="08:00")
    body = svc.slot([first, second])
    for _ in range(2):
        assert (await svc.deliver("reserve.slot", body)).status_code == 200
    events = await svc.events("slot.reserved")
    assert events[0] == events[1] and events[0]["master_id"] == second
    assert await svc.pool.fetchval("SELECT count(*) FROM slot_booking") == 1


async def test_inactive_master_and_no_free_slot(svc):
    key = await svc.master(active=False)
    assert (await svc.deliver("reserve.slot", svc.slot([key]))).status_code == 200
    assert (await svc.events("slot.reservation_failed"))[-1]["reason"] == "no_free_slot"


async def test_concurrent_slots_never_overlap(svc):
    key = await svc.master()
    bodies = [svc.slot([key]) for _ in range(2)]
    for r in await asyncio.gather(*(svc.deliver("reserve.slot", b) for b in bodies)):
        assert r.status_code == 200, r.text
    rows = await svc.pool.fetch("SELECT period FROM slot_booking ORDER BY lower(period)")
    assert len(rows) == 2 and rows[0]["period"].upper <= rows[1]["period"].lower


@pytest.mark.parametrize("resource", ["slot", "materials"])
@pytest.mark.parametrize("release_first", [False, True])
async def test_release_closes_attempt_and_late_reserve_cannot_reopen(svc, resource, release_first):
    if resource == "slot":
        body = svc.slot([await svc.master()])
    else:
        body = svc.attempt(work_type="electrical", items=[{"material_id": await svc.material(), "quantity": 2}])
    if not release_first:
        assert (await svc.deliver("reserve." + resource, body)).status_code == 200
    release = {k: body[k] for k in ("assignment_id", "attempt")}
    for _ in range(2):
        assert (await svc.deliver("release." + resource, release)).status_code == 200
    assert (await svc.deliver("reserve." + resource, body)).status_code == 200
    assert (await svc.events(resource + ".reservation_failed"))[-1]["reason"] == "attempt_closed"
    assert len(await svc.events(resource + ".released")) == 2
    if resource == "materials":
        assert await svc.pool.fetchval("SELECT sum(reserved) FROM material") == 0


async def test_materials_all_or_nothing_full_missing_list(svc):
    keys = [await svc.material(3), await svc.material(1), await svc.material(0)]
    body = svc.attempt(work_type="electrical", items=[{"material_id": key, "quantity": 2} for key in keys])
    assert (await svc.deliver("reserve.materials", body)).status_code == 200
    event = (await svc.events("materials.reservation_failed"))[-1]
    assert event["reason"] == "insufficient_stock" and len(event["missing"]) == 2
    assert await svc.pool.fetchval("SELECT sum(reserved) FROM material") == 0
    assert await svc.pool.fetchval("SELECT count(*) FROM material_reservation") == 0


async def test_unknown_material_and_missing_kit(svc):
    for items in (None, [{"material_id": str(uuid4()), "quantity": 1}]):
        assert (await svc.deliver("reserve.materials", svc.attempt(work_type="electrical", items=items))).status_code == 200
    assert all(e["reason"] == "unknown_material" for e in await svc.events("materials.reservation_failed"))


async def test_kit_reservation_dedup_consume_and_release_after_consumed(svc):
    key = await svc.material(10)
    r = await svc.client.put("/work-kits/electrical", headers=svc.auth(), json={"items": [{"material_id": key, "quantity": 2}]})
    assert r.status_code == 200
    loaded = await svc.client.get("/work-kits/electrical", headers=svc.auth())
    assert loaded.json()["items"] == [{"material_id": key, "quantity": 2}]
    body = svc.attempt(work_type="electrical", items=None)
    mid = uuid4()
    for _ in range(2):
        assert (await svc.deliver("reserve.materials", body, mid)).status_code == 200
    assert (await svc.deliver("reserve.materials", body)).status_code == 200
    assert await svc.pool.fetchval("SELECT reserved FROM material") == 2
    events = await svc.events("materials.reserved")
    assert len(events) == 2 and events[0] == events[1]
    closed = {"request_id": body["request_id"], "master_id": str(uuid4()), "closed_at": "2026-12-01T12:00:00Z"}
    for _ in range(2):
        assert (await svc.deliver("request.closed", closed)).status_code == 200
    assert await svc.pool.fetchval("SELECT status FROM material_reservation") == "consumed"
    assert dict(await svc.pool.fetchrow("SELECT on_hand,reserved FROM material")) == {"on_hand": 8, "reserved": 0}
    await svc.deliver("release.materials", body)
    assert dict(await svc.pool.fetchrow("SELECT on_hand,reserved FROM material")) == {"on_hand": 8, "reserved": 0}


async def test_concurrent_material_reservations_cannot_oversell(svc):
    key = await svc.material(3)
    bodies = [svc.attempt(work_type="electrical", items=[{"material_id": key, "quantity": 2}]) for _ in range(2)]
    responses = await asyncio.gather(*(svc.deliver("reserve.materials", body) for body in bodies))
    assert all(r.status_code == 200 for r in responses)
    assert await svc.pool.fetchval("SELECT reserved FROM material") == 2
    assert len(await svc.events("materials.reserved")) == len(await svc.events("materials.reservation_failed")) == 1


async def test_concurrent_same_attempt_only_one_reservation(svc):
    key = await svc.material(10)
    body = svc.attempt(work_type="electrical", items=[{"material_id": key, "quantity": 2}])
    responses = await asyncio.gather(*(svc.deliver("reserve.materials", body) for _ in range(2)))
    assert all(r.status_code == 200 for r in responses)
    assert await svc.pool.fetchval("SELECT reserved FROM material") == 2
    assert await svc.pool.fetchval("SELECT count(*) FROM material_reservation") == 1


async def test_receipts_and_invalid_kit_leave_old_kit(svc):
    key = await svc.material(1)
    r = await svc.client.post(f"/materials/{key}/receipts", headers=svc.auth(), json={"quantity": 4})
    assert r.json()["available"] == 5
    r = await svc.client.put("/work-kits/plumbing", headers=svc.auth(), json={"items": [{"material_id": key, "quantity": 1}]})
    assert r.status_code == 200
    r = await svc.client.put("/work-kits/plumbing", headers=svc.auth(), json={"items": [{"material_id": str(uuid4()), "quantity": 1}]})
    assert r.status_code == 422
    assert await svc.pool.fetchval("SELECT count(*) FROM work_kit") == 1


@pytest.mark.parametrize("key,body", [("reserve.slot", {}), ("release.slot", {"attempt": 0}),
    ("reserve.materials", {"work_type": "bad"}), ("request.closed", {})])
async def test_invalid_messages_rollback_processed_marker(svc, key, body):
    assert (await svc.deliver(key, body)).status_code == 422
    assert await svc.pool.fetchval("SELECT count(*) FROM processed_message") == 0


async def test_expired_window_is_answered_with_no_free_slot(svc, monkeypatch):
    # Повторний підбір чи ручне призначення після кінця бажаного вікна.
    monkeypatch.setattr("app.handlers.now", lambda: datetime(2026, 12, 2, tzinfo=timezone.utc))
    assert (await svc.deliver("reserve.slot", svc.slot([await svc.master()]))).status_code == 200
    assert (await svc.events("slot.reservation_failed"))[0]["reason"] == "no_free_slot"
    assert not await svc.events("slot.reserved")
