"""HTTP API сервісу Призначення — docs/assignment-service.md, розділ 4."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator

from app import saga
from app.core.db import transaction
from app.core.errors import ApiError
from app.core.security import Principal, require_role
from app.models import iso

router = APIRouter()


def _interval(start, end) -> dict | None:
    return {"from": iso(start), "to": iso(end)} if start and end else None


def card(a) -> dict:
    """Наряд для майстра й диспетчера."""
    return {
        "id": str(a["id"]),
        "request_id": str(a["request_id"]),
        "state": a["state"],
        "attempt": a["attempt"],
        "work_type": a["work_type"],
        "urgency": a["urgency"],
        "district": a["district"],
        "address": a["address"],
        "description": a["description"],
        "preferred_window": _interval(a["preferred_from"], a["preferred_to"]),
        "master_id": str(a["master_id"]) if a["master_id"] else None,
        "slot": _interval(a["slot_from"], a["slot_to"]),
        "confirm_deadline": iso(a["confirm_deadline"]) if a["confirm_deadline"] else None,
        "failure_reason": a["failure_reason"],
    }


class Reject(BaseModel):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("поясніть причину відмови")
        return value


class Manual(BaseModel):
    master_id: UUID


# ── майстер ──────────────────────────────────────────────────────────────────


@router.get("/my/assignments")
async def my_assignments(request: Request, user: Principal = Depends(require_role("master"))):
    """Мої наряди: що чекають підтвердження й прийняті."""
    rows = await request.app.state.pool.fetch(
        """SELECT * FROM assignment
            WHERE master_id = $1 AND state IN ('ISSUED', 'ACCEPTED')
            ORDER BY slot_from, created_at""",
        user.id,
    )
    return [card(a) for a in rows]


@router.post("/assignments/{assignment_id}/accept")
async def accept(assignment_id: UUID, request: Request, user: Principal = Depends(require_role("master"))):
    async with transaction(request.app.state.pool) as conn:
        return card(await saga.accept(conn, request.app.state.saga_config, assignment_id, user.id))


@router.post("/assignments/{assignment_id}/reject")
async def reject(
    assignment_id: UUID, body: Reject, request: Request, user: Principal = Depends(require_role("master"))
):
    async with transaction(request.app.state.pool) as conn:
        return card(await saga.reject(conn, request.app.state.saga_config, assignment_id, user.id, body.reason))


# ── диспетчер ────────────────────────────────────────────────────────────────


@router.get("/queue")
async def queue(request: Request, _: Principal = Depends(require_role("dispatcher"))):
    """Заявки, для яких автоматичний підбір не знайшов майстра: термінові — першими."""
    rows = await request.app.state.pool.fetch(
        """SELECT q.reason, q.enqueued_at, a.*
             FROM queue_item q JOIN assignment a ON a.id = q.assignment_id
            WHERE q.resolved_at IS NULL
            ORDER BY q.priority DESC, q.enqueued_at"""
    )
    return [
        {
            "assignment_id": str(a["id"]),
            "request_id": str(a["request_id"]),
            "reason": a["reason"],
            "enqueued_at": iso(a["enqueued_at"]),
            "attempts": a["attempt"],
            "work_type": a["work_type"],
            "urgency": a["urgency"],
            "district": a["district"],
            "address": a["address"],
            "description": a["description"],
            "preferred_window": _interval(a["preferred_from"], a["preferred_to"]),
        }
        for a in rows
    ]


@router.get("/assignments/{assignment_id}/candidates")
async def candidates(assignment_id: UUID, request: Request, _: Principal = Depends(require_role("dispatcher"))):
    """Активні майстри для ручного призначення: чи підходять за типом робіт і районом, скільки нарядів попереду."""
    async with request.app.state.pool.acquire() as conn:
        a = await conn.fetchrow("SELECT * FROM assignment WHERE id = $1", assignment_id)
        if a is None:
            raise ApiError(404, "not_found", "Наряд не знайдено")
        return await saga.list_masters_for(conn, a)


@router.post("/assignments/{assignment_id}/manual")
async def manual(
    assignment_id: UUID, body: Manual, request: Request, user: Principal = Depends(require_role("dispatcher"))
):
    async with transaction(request.app.state.pool) as conn:
        return card(
            await saga.assign_manually(conn, request.app.state.saga_config, assignment_id, body.master_id, user.id)
        )


# ── картка ───────────────────────────────────────────────────────────────────


@router.post("/assignments/{assignment_id}/reassign")
async def reassign(
    assignment_id: UUID, body: Manual, request: Request, user: Principal = Depends(require_role("dispatcher"))
):
    async with transaction(request.app.state.pool) as conn:
        return card(await saga.reassign(conn, request.app.state.saga_config, assignment_id, body.master_id, user.id))


@router.get("/assignments/{assignment_id}")
async def get_assignment(
    assignment_id: UUID, request: Request, user: Principal = Depends(require_role("dispatcher", "master"))
):
    a = await request.app.state.pool.fetchrow("SELECT * FROM assignment WHERE id = $1", assignment_id)
    if a is None:
        raise ApiError(404, "not_found", "Наряд не знайдено")
    if user.role == "master" and a["master_id"] != user.id:
        raise ApiError(403, "not_your_assignment", "Цей наряд видано не вам")
    return card(a)
