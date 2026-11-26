"""HTTP API ПЗ3; перевірки ролі й власника виконуються на сервері."""

from uuid import UUID
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app import service
from app.core.db import transaction
from app.core.security import Principal, current_principal, require_role
from app.models import CreateRequest
from app.search import AddressQuery, RequestQuery, page

router = APIRouter()


@router.post("/requests", status_code=201)
async def create(body: CreateRequest, request: Request, user: Principal = Depends(require_role("client"))):
    async with transaction(request.app.state.pool) as conn:
        return service.card(await service.create(conn, body, user))


@router.get("/requests/my")
async def my(request: Request, user: Principal = Depends(require_role("client"))):
    rows = await request.app.state.pool.fetch("SELECT * FROM request WHERE client_id=$1 ORDER BY created_at DESC,id", user.id)
    return [service.card(row) for row in rows]


@router.get("/requests")
async def search(request: Request, query: Annotated[RequestQuery, Query()],
                 user: Principal = Depends(require_role("dispatcher"))):
    return await page(request.app.state.pool, query)


@router.get("/requests/by-address")
async def by_address(request: Request, query: Annotated[AddressQuery, Query()],
                     user: Principal = Depends(require_role("dispatcher"))):
    return await page(request.app.state.pool, query)


@router.get("/requests/{request_id}")
async def get(request_id: UUID, request: Request, user: Principal = Depends(current_principal)):
    async with request.app.state.pool.acquire() as conn:
        row = await service.find(conn, request_id)
        service.check_read(row, user)
        return service.card(row)


@router.post("/requests/{request_id}/cancel")
async def cancel(request_id: UUID, request: Request, user: Principal = Depends(require_role("client", "dispatcher"))):
    async with transaction(request.app.state.pool) as conn:
        return service.card(await service.action(conn, request_id, user, "cancel"))


@router.post("/requests/{request_id}/close")
async def close(request_id: UUID, request: Request, user: Principal = Depends(require_role("master"))):
    async with transaction(request.app.state.pool) as conn:
        return service.card(await service.action(conn, request_id, user, "close"))
