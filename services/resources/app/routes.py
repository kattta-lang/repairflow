"""API диспетчера та особистий календар майстра (ПЗ3)."""

from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, Query, Request
from pydantic import AwareDatetime

from app import catalog, domain, models
from app.core.db import transaction
from app.core.errors import ApiError
from app.core.security import Principal, require_role

router = APIRouter()
dispatcher = require_role("dispatcher")


@router.get("/masters")
async def masters(request: Request, _: Principal = Depends(dispatcher)):
    async with request.app.state.pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM master ORDER BY full_name,id")
        days = await conn.fetch("SELECT * FROM work_schedule ORDER BY weekday")
    return [{**catalog.master_card(row), "schedule": [
        {"weekday": d["weekday"], "start_time": d["start_time"].isoformat(), "end_time": d["end_time"].isoformat()}
        for d in days if d["master_id"] == row["id"]]} for row in rows]


@router.post("/masters", status_code=201)
async def add_master(body: models.NewMaster, request: Request, _: Principal = Depends(dispatcher)):
    async with transaction(request.app.state.pool) as conn:
        return catalog.master_card(await catalog.create_master(conn, body))


@router.patch("/masters/{master_id}")
async def patch_master(master_id: UUID, body: models.PatchMaster, request: Request, _: Principal = Depends(dispatcher)):
    async with transaction(request.app.state.pool) as conn:
        return catalog.master_card(await catalog.update_master(conn, master_id, body))


@router.put("/masters/{master_id}/schedule")
async def schedule(master_id: UUID, body: models.Schedule, request: Request, _: Principal = Depends(dispatcher)):
    async with transaction(request.app.state.pool) as conn:
        return await catalog.schedule(conn, master_id, body)


@router.get("/masters/{master_id}/calendar")
async def calendar(master_id: UUID, request: Request, start: AwareDatetime = Query(alias="from"),
                   end: AwareDatetime = Query(alias="to"), user: Principal = Depends(require_role("dispatcher", "master"))):
    if user.role == "master" and user.id != master_id:
        raise ApiError(403, "forbidden", "Доступний лише власний календар")
    if end <= start:
        raise ApiError(422, "invalid_interval", "Кінець інтервалу має бути пізніше за початок")
    async with request.app.state.pool.acquire() as conn:
        master = await catalog.get_master(conn, master_id)
        rows = await conn.fetch("SELECT * FROM slot_booking WHERE master_id=$1 AND period && tstzrange($2,$3,'[)') ORDER BY lower(period)", master_id, start, end)
    return {"master": catalog.master_card(master), "bookings": [catalog.booking_card(row) for row in rows]}


@router.get("/materials")
async def materials(request: Request, _: Principal = Depends(dispatcher)):
    return [catalog.material_card(r) for r in await request.app.state.pool.fetch("SELECT * FROM material ORDER BY name,id")]


@router.post("/materials", status_code=201)
async def add_material(body: models.NewMaterial, request: Request, _: Principal = Depends(dispatcher)):
    async with transaction(request.app.state.pool) as conn:
        try:
            async with conn.transaction():
                row = await conn.fetchrow("INSERT INTO material (sku,name,unit,on_hand) VALUES ($1,$2,$3,$4) RETURNING *",
                                          body.sku, body.name, body.unit, body.on_hand)
        except asyncpg.UniqueViolationError as exc:
            raise ApiError(409, "already_exists", "Матеріал із таким артикулом уже існує") from exc
        return catalog.material_card(row)


@router.post("/materials/{material_id}/receipts")
async def receipt(material_id: UUID, body: models.Receipt, request: Request, _: Principal = Depends(dispatcher)):
    async with transaction(request.app.state.pool) as conn:
        row = await conn.fetchrow("SELECT * FROM material WHERE id=$1 FOR UPDATE", material_id)
        if row is None:
            raise ApiError(404, "not_found", "Матеріал не знайдено")
        if row["on_hand"] + body.quantity > 2147483647:
            raise ApiError(422, "stock_overflow", "Перевищено допустиму кількість матеріалу")
        return catalog.material_card(await conn.fetchrow("UPDATE material SET on_hand=on_hand+$2,updated_at=now() WHERE id=$1 RETURNING *", material_id, body.quantity))


@router.put("/work-kits/{work_type}")
async def kit(work_type: models.WorkType, body: models.Kit, request: Request, _: Principal = Depends(dispatcher)):
    wanted = domain.quantities([item.model_dump() for item in body.items])
    if any(q > 2147483647 for q in wanted.values()):
        raise ApiError(422, "quantity_overflow", "Перевищено допустиму кількість матеріалу")
    async with transaction(request.app.state.pool) as conn:
        # Серіалізуємо заміну одного комплекту навіть тоді, коли він ще порожній.
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", "kit:" + work_type)
        known = await conn.fetch("SELECT id FROM material WHERE id=ANY($1::uuid[])", list(wanted))
        if len(known) != len(wanted):
            raise ApiError(422, "unknown_material", "Комплект містить невідомий матеріал")
        await conn.execute("DELETE FROM work_kit WHERE work_type=$1", work_type)
        await conn.executemany("INSERT INTO work_kit VALUES ($1,$2,$3)", [(work_type, key, value) for key, value in wanted.items()])
    return {"work_type": work_type, "items": [{"material_id": str(k), "quantity": v} for k, v in wanted.items()]}


@router.get("/work-kits/{work_type}")
async def get_kit(work_type: models.WorkType, request: Request, _: Principal = Depends(dispatcher)):
    rows = await request.app.state.pool.fetch("SELECT material_id,quantity FROM work_kit WHERE work_type=$1 ORDER BY material_id", work_type)
    return {"work_type": work_type, "items": [{"material_id": str(r["material_id"]), "quantity": r["quantity"]} for r in rows]}
