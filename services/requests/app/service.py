"""Операції заявки: зміни, історія та outbox завжди в транзакції виклику."""

import json
import re
from uuid import UUID, uuid4

from app import status
from app.core.correlation import get_correlation_id, set_correlation_id
from app.core.errors import ApiError
from app.core.messaging import publish
from app.models import iso


def address_key(value: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", value.lower(), flags=re.UNICODE).split())


def state(row) -> status.RequestState:
    return status.RequestState(**{key: row[key] for key in (
        "status", "attempt", "attempt_finished", "order_received", "escalated", "escalation_reason",
    )})


def card(row) -> dict:
    result = dict(row)
    # Нормалізація адреси та внутрішні прапорці не є частиною публічної картки.
    for key in ("address_key", "attempt_finished", "order_received"):
        result.pop(key, None)
    for key, value in result.items():
        if isinstance(value, UUID):
            result[key] = str(value)
        elif hasattr(value, "tzinfo"):
            result[key] = iso(value)
    result["preferred_window"] = {"from": result.pop("preferred_from"), "to": result.pop("preferred_to")}
    start, end = result.pop("slot_from"), result.pop("slot_to")
    result["slot"] = {"from": start, "to": end} if start and end else None
    return result


def check_read(row, user):
    allowed = (
        user.role == "dispatcher"
        or user.role == "client" and row["client_id"] == user.id
        or user.role == "master" and row["master_id"] == user.id
        and row["status"] in {"assigned", "in_progress"}
    )
    if not allowed:
        raise ApiError(403, "forbidden", "Немає доступу до цієї заявки")


async def find(conn, request_id, *, lock=False):
    row = await conn.fetchrow("SELECT * FROM request WHERE id = $1" + (" FOR UPDATE" if lock else ""), request_id)
    if row is None:
        raise ApiError(404, "not_found", "Заявку не знайдено")
    return row


async def history(conn, row, transition, actor, *, actor_id=None, message_id=None, detail=None):
    await conn.execute(
        """INSERT INTO request_history
           (request_id, from_status, to_status, reason, actor, actor_id, message_id, correlation_id, detail)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb)""",
        row["id"], row.get("status"), transition.state.status.value, transition.reason,
        actor, actor_id, message_id, row["correlation_id"], json.dumps(detail) if detail is not None else None,
    )


async def create(conn, body, user):
    transition = status.create_request(role=user.role)
    request_id = uuid4()
    correlation = UUID(get_correlation_id())
    row = await conn.fetchrow(
        """INSERT INTO request (id,client_id,correlation_id,work_type,urgency,district,address,address_key,
           description,contact_name,contact_phone,preferred_from,preferred_to,status)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,'new') RETURNING *""",
        request_id, user.id, correlation, body.work_type, body.urgency, body.district,
        body.address, address_key(body.address), body.description, body.contact_name, body.contact_phone,
        body.preferred_window.start, body.preferred_window.end,
    )
    await history(conn, {**dict(row), "status": None}, transition, "client", actor_id=user.id)
    await publish(conn, "request.created", {
        "request_id": str(request_id), "work_type": body.work_type, "urgency": body.urgency,
        "district": body.district, "address": body.address, "description": body.description,
        "preferred_window": {"from": iso(body.preferred_window.start), "to": iso(body.preferred_window.end)},
        "created_at": iso(row["created_at"]),
    })
    return row


async def action(conn, request_id, user, name):
    row = await find(conn, request_id, lock=True)
    # Перевірка власника до перевірки статусу: чужі дані не розкриваються.
    if name == "cancel":
        if user.role != "dispatcher" and not (user.role == "client" and row["client_id"] == user.id):
            raise ApiError(403, "forbidden", "Скасувати може власник заявки або диспетчер")
        fn = lambda: status.cancel_request(state(row), role=user.role, is_owner=row["client_id"] == user.id)
    else:
        if user.role != "master" or row["master_id"] != user.id:
            raise ApiError(403, "forbidden", "Закрити роботу може лише майстер цієї заявки")
        fn = lambda: status.close_request(state(row), role=user.role, is_assigned_master=True)
    try:
        transition = fn()
    except status.TransitionNotAllowed as exc:
        raise ApiError(409, "invalid_status", str(exc)) from exc
    updated = await conn.fetchrow(
        """UPDATE request SET status=$2, updated_at=now(),
           cancelled_by=CASE WHEN $2='cancelled' THEN $3 ELSE cancelled_by END,
           closed_at=CASE WHEN $2='closed' THEN now() ELSE closed_at END WHERE id=$1 RETURNING *""",
        request_id, transition.state.status.value, user.role,
    )
    await history(conn, row, transition, user.role, actor_id=user.id)
    set_correlation_id(str(row["correlation_id"]))
    payload = {"request_id": str(request_id)}
    if name == "cancel":
        payload.update(cancelled_by=user.role, cancelled_at=iso(updated["updated_at"]))
        key = "request.cancelled"
    else:
        payload.update(master_id=str(row["master_id"]), closed_at=iso(updated["closed_at"]))
        key = "request.closed"
    await publish(conn, key, payload)
    return updated
