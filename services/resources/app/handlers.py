"""Резерви й компенсації: команди обробляються в транзакції каркаса."""

from datetime import datetime, timezone

import asyncpg
from pydantic import ValidationError

from app import catalog, domain, models
from app.core.messaging import Message, MessageRejected, publish

MODELS = {"reserve.slot": models.ReserveSlot, "release.slot": models.Attempt,
          "reserve.materials": models.ReserveMaterials, "release.materials": models.Attempt,
          "request.closed": models.RequestClosed}


def now():
    return datetime.now(timezone.utc)


def ids(body):
    result = {"assignment_id": str(body.assignment_id), "attempt": body.attempt}
    if hasattr(body, "request_id"):
        result["request_id"] = str(body.request_id)
    return result


async def attempt_lock(conn, body, resource):
    # Закриття порожньої спроби та її запізніле резервування також серіалізовані.
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))",
                       f"{body.assignment_id}:{body.attempt}:{resource}")


async def closed(conn, body, resource):
    return await conn.fetchval("SELECT EXISTS(SELECT 1 FROM closed_attempt WHERE assignment_id=$1 AND attempt=$2 AND resource=$3)", body.assignment_id, body.attempt, resource)


async def close_attempt(conn, body, resource):
    await conn.execute("INSERT INTO closed_attempt VALUES ($1,$2,$3) ON CONFLICT DO NOTHING", body.assignment_id, body.attempt, resource)


async def emit_slot(conn, body, row):
    await publish(conn, "slot.reserved", {**ids(body), "master_id": str(row["master_id"]),
                  "slot_id": str(row["id"]), "slot": catalog.booking_card(row)["slot"]})


async def reserve_slot(conn, body):
    await attempt_lock(conn, body, "slot")
    if await closed(conn, body, "slot"):
        await publish(conn, "slot.reservation_failed", {**ids(body), "reason": "attempt_closed"})
        return
    existing = await conn.fetchrow("SELECT * FROM slot_booking WHERE assignment_id=$1 AND attempt=$2", body.assignment_id, body.attempt)
    if existing:
        if existing["request_id"] != body.request_id:
            raise MessageRejected("Спроба вже належить іншій заявці")
        await emit_slot(conn, body, existing)
        return
    # Однаковий порядок блокування кандидатів запобігає взаємному очікуванню
    # конкурентних GiST-вставок; EXCLUDE залишається остаточною гарантією БД.
    masters = {r["id"]: r for r in await conn.fetch("SELECT * FROM master WHERE id=ANY($1::uuid[]) ORDER BY id FOR UPDATE", body.candidates)}
    days = await conn.fetch("SELECT * FROM work_schedule WHERE master_id=ANY($1::uuid[])", body.candidates)
    bookings = await conn.fetch("SELECT * FROM slot_booking WHERE master_id=ANY($1::uuid[]) AND status='reserved' AND period && tstzrange($2,$3,'[)')", body.candidates, body.window.start, body.window.end)
    candidates = [domain.Candidate(key, masters[key]["active"],
                  {d["weekday"]: (d["start_time"], d["end_time"]) for d in days if d["master_id"] == key},
                  tuple((r["period"].lower, r["period"].upper) for r in bookings if r["master_id"] == key))
                  for key in dict.fromkeys(body.candidates) if key in masters]
    for start, _, master_id, end in domain.slot_options(candidates, body.window.start, body.window.end, body.duration_minutes, now()):
        try:
            async with conn.transaction():
                row = await conn.fetchrow("""INSERT INTO slot_booking (master_id,assignment_id,attempt,request_id,period)
                    VALUES ($1,$2,$3,$4,tstzrange($5,$6,'[)')) RETURNING *""",
                    master_id, body.assignment_id, body.attempt, body.request_id, start, end)
        except asyncpg.ExclusionViolationError:
            continue
        await emit_slot(conn, body, row)
        return
    await publish(conn, "slot.reservation_failed", {**ids(body), "reason": "no_free_slot"})


async def release_slot(conn, body):
    await attempt_lock(conn, body, "slot")
    await conn.execute("UPDATE slot_booking SET status='released',released_at=now() WHERE assignment_id=$1 AND attempt=$2 AND status='reserved'", body.assignment_id, body.attempt)
    await close_attempt(conn, body, "slot")
    await publish(conn, "slot.released", ids(body))


async def emit_materials(conn, body, reservation):
    items = await conn.fetch("SELECT material_id,quantity FROM material_reservation_item WHERE reservation_id=$1 ORDER BY material_id", reservation["id"])
    await publish(conn, "materials.reserved", {**ids(body), "reservation_id": str(reservation["id"]),
                  "items": [{"material_id": str(r["material_id"]), "quantity": r["quantity"]} for r in items]})


async def reserve_materials(conn, body):
    await attempt_lock(conn, body, "materials")
    if await closed(conn, body, "materials"):
        await publish(conn, "materials.reservation_failed", {**ids(body), "reason": "attempt_closed"})
        return
    existing = await conn.fetchrow("SELECT * FROM material_reservation WHERE assignment_id=$1 AND attempt=$2", body.assignment_id, body.attempt)
    if existing:
        if existing["request_id"] != body.request_id:
            raise MessageRejected("Спроба вже належить іншій заявці")
        await emit_materials(conn, body, existing)
        return
    if body.items is None:
        items = await conn.fetch("SELECT material_id,quantity FROM work_kit WHERE work_type=$1", body.work_type)
        if not items:
            await publish(conn, "materials.reservation_failed", {**ids(body), "reason": "unknown_material"})
            return
    else:
        items = [item.model_dump() for item in body.items]
    wanted = domain.quantities(items)
    stock = await conn.fetch("SELECT * FROM material WHERE id=ANY($1::uuid[]) ORDER BY id FOR UPDATE", list(wanted))
    reason, missing = domain.stock_shortage(wanted, {r["id"]: (r["on_hand"], r["reserved"]) for r in stock})
    if reason:
        await publish(conn, "materials.reservation_failed", {**ids(body), "reason": reason, "missing": missing})
        return
    reservation = await conn.fetchrow("INSERT INTO material_reservation (assignment_id,attempt,request_id) VALUES ($1,$2,$3) RETURNING *", body.assignment_id, body.attempt, body.request_id)
    for key, quantity in sorted(wanted.items()):
        await conn.execute("UPDATE material SET reserved=reserved+$2,updated_at=now() WHERE id=$1", key, quantity)
        await conn.execute("INSERT INTO material_reservation_item VALUES ($1,$2,$3)", reservation["id"], key, quantity)
    await emit_materials(conn, body, reservation)


async def finish_reservation(conn, reservation, *, consume=False):
    if reservation["status"] != "reserved":
        return
    items = await conn.fetch("""SELECT i.material_id,i.quantity FROM material_reservation_item i
        JOIN material m ON m.id=i.material_id WHERE i.reservation_id=$1 ORDER BY m.id FOR UPDATE OF m""", reservation["id"])
    for item in items:
        await conn.execute("UPDATE material SET reserved=reserved-$2,on_hand=on_hand-$3,updated_at=now() WHERE id=$1",
                           item["material_id"], item["quantity"], item["quantity"] if consume else 0)
    await conn.execute("UPDATE material_reservation SET status=$2,closed_at=now() WHERE id=$1", reservation["id"], "consumed" if consume else "released")


async def release_materials(conn, body):
    await attempt_lock(conn, body, "materials")
    row = await conn.fetchrow("SELECT * FROM material_reservation WHERE assignment_id=$1 AND attempt=$2 FOR UPDATE", body.assignment_id, body.attempt)
    if row:
        await finish_reservation(conn, row)
    await close_attempt(conn, body, "materials")
    await publish(conn, "materials.released", ids(body))


async def request_closed(conn, body):
    rows = await conn.fetch("SELECT * FROM material_reservation WHERE request_id=$1 ORDER BY id FOR UPDATE", body.request_id)
    for row in rows:
        await finish_reservation(conn, row, consume=True)


FUNCTIONS = {"reserve.slot": reserve_slot, "release.slot": release_slot, "reserve.materials": reserve_materials,
             "release.materials": release_materials, "request.closed": request_closed}


async def on_message(conn, msg: Message):
    try:
        body = MODELS[msg.routing_key].model_validate(msg.payload)
    except ValidationError as exc:
        raise MessageRejected(str(exc.errors(include_input=False))) from exc
    await FUNCTIONS[msg.routing_key](conn, body)


HANDLERS = {key: on_message for key in MODELS}
