"""Довідники та склад: SQL лише у власній базі Resources."""

import asyncpg

from app.core.errors import ApiError
from app.core.messaging import publish
from app.models import MasterData, iso


def master_card(row):
    return {"id": str(row["id"]), **{key: row[key] for key in (
        "full_name", "phone", "specializations", "districts", "active", "version",
    )}}


def material_card(row):
    return {"id": str(row["id"]), **{key: row[key] for key in ("sku", "name", "unit", "on_hand", "reserved")},
            "available": row["on_hand"] - row["reserved"]}


def booking_card(row):
    return {"id": str(row["id"]), "master_id": str(row["master_id"]), "assignment_id": str(row["assignment_id"]),
            "request_id": str(row["request_id"]), "attempt": row["attempt"], "status": row["status"],
            "slot": {"from": iso(row["period"].lower), "to": iso(row["period"].upper)}}


async def get_master(conn, master_id, *, lock=False):
    row = await conn.fetchrow("SELECT * FROM master WHERE id=$1" + (" FOR UPDATE" if lock else ""), master_id)
    if row is None:
        raise ApiError(404, "not_found", "Майстра не знайдено")
    return row


async def emit_master(conn, row):
    body = master_card(row)
    body["master_id"] = body.pop("id")
    await publish(conn, "master.updated", body)


async def create_master(conn, body):
    try:
        async with conn.transaction():
            row = await conn.fetchrow(
                """INSERT INTO master (id,full_name,phone,specializations,districts,active)
                   VALUES ($1,$2,$3,$4,$5,$6) RETURNING *""",
                body.id, body.full_name, body.phone, body.specializations, body.districts, body.active,
            )
    except asyncpg.UniqueViolationError as exc:
        raise ApiError(409, "already_exists", "Майстер уже існує") from exc
    await emit_master(conn, row)
    return row


async def update_master(conn, master_id, body):
    row = await get_master(conn, master_id, lock=True)
    data = MasterData.model_validate({**master_card(row), **body.model_dump(exclude_unset=True)})
    row = await conn.fetchrow(
        """UPDATE master SET full_name=$2,phone=$3,specializations=$4,districts=$5,active=$6,
           version=version+1,updated_at=now() WHERE id=$1 RETURNING *""",
        master_id, data.full_name, data.phone, data.specializations, data.districts, data.active,
    )
    await emit_master(conn, row)
    return row


async def schedule(conn, master_id, body):
    await get_master(conn, master_id, lock=True)
    await conn.execute("DELETE FROM work_schedule WHERE master_id=$1", master_id)
    await conn.executemany("INSERT INTO work_schedule (master_id,weekday,start_time,end_time) VALUES ($1,$2,$3,$4)",
                           [(master_id, d.weekday, d.start_time, d.end_time) for d in body.days])
    row = await conn.fetchrow("UPDATE master SET version=version+1,updated_at=now() WHERE id=$1 RETURNING *", master_id)
    await emit_master(conn, row)
    return {"days": [d.model_dump(mode="json") for d in body.days]}
