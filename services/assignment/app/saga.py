"""Сага видачі наряду — docs/assignment-service.md, розділ 2.

Кожна функція — один перехід і виконується в транзакції викликача
(обробник повідомлення або HTTP-запит). Рядок наряду береться з
блокуванням FOR UPDATE: подія, дія майстра й скасування можуть прийти
одночасно. Зміна стану й повідомлення іншим сервісам — та сама
транзакція (publish пише в outbox).

Подія, що не відповідає поточному стану чи спробі, — запізніла або
повторна: вона записується в журнал (saga_step, outcome = ignored) і
нічого не змінює.
"""

import json
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import asyncpg

from app.core.correlation import set_correlation_id
from app.core.errors import ApiError
from app.core.messaging import publish
from app.models import (
    AttemptRef,
    MasterUpdated,
    MaterialsReservationFailed,
    MaterialsReserved,
    RequestCancelled,
    RequestClosed,
    RequestCreated,
    SlotReservationFailed,
    SlotReserved,
    iso,
)

MAX_CANDIDATES = 10
# Поки чекаємо на Ресурси чи майстра, ресурс «у грі» — його треба звільняти.
HELD = ("requested", "reserved")


@dataclass(frozen=True)
class SagaConfig:
    max_attempts: int
    confirm_timeout_seconds: int
    # На ПЗ3 тривалість робіт однакова для всіх типів (contracts.md, reserve.slot).
    duration_minutes: int = 120


def load_saga_config(env=os.environ) -> SagaConfig:
    return SagaConfig(
        max_attempts=int(env.get("ASSIGNMENT_MAX_ATTEMPTS", "3")),
        confirm_timeout_seconds=int(env.get("ASSIGNMENT_CONFIRM_TIMEOUT_SECONDS", "900")),
    )


# ── допоміжне ────────────────────────────────────────────────────────────────


async def _locked(conn: asyncpg.Connection, assignment_id: uuid.UUID) -> asyncpg.Record | None:
    return await conn.fetchrow("SELECT * FROM assignment WHERE id = $1 FOR UPDATE", assignment_id)


async def _update(conn: asyncpg.Connection, a: asyncpg.Record, **fields) -> asyncpg.Record:
    names = list(fields)
    sets = ", ".join(f"{name} = ${i + 2}" for i, name in enumerate(names))
    return await conn.fetchrow(
        f"UPDATE assignment SET {sets}, updated_at = now() WHERE id = $1 RETURNING *",
        a["id"],
        *(fields[name] for name in names),
    )


async def _step(conn, a, step: str, outcome: str, detail: dict | None = None) -> None:
    await conn.execute(
        "INSERT INTO saga_step (assignment_id, attempt, step, outcome, detail) VALUES ($1, $2, $3, $4, $5::jsonb)",
        a["id"],
        a["attempt"],
        step,
        outcome,
        json.dumps(detail, ensure_ascii=False) if detail is not None else None,
    )


async def _emit(conn, a, routing_key: str, payload: dict) -> None:
    """Повідомлення процесу — завжди з correlation ID заявки, хто б не спричинив перехід."""
    token = set_correlation_id(str(a["correlation_id"]))
    try:
        await publish(conn, routing_key, payload)
    finally:
        token.var.reset(token)


def _ref(a) -> dict:
    return {"assignment_id": str(a["id"]), "attempt": a["attempt"]}


def _ids(a) -> dict:
    return {**_ref(a), "request_id": str(a["request_id"])}


async def _cancel_timeouts(conn, a) -> None:
    await conn.execute(
        "UPDATE scheduled_timeout SET status = 'cancelled' WHERE assignment_id = $1 AND status = 'pending'", a["id"]
    )


# ── підбір (розділ 3) ────────────────────────────────────────────────────────

# Завантаження — наряди майстра, що ще попереду: видані й прийняті, час
# яких не минув. Рахується з таблиці, а не лічильником.
_LOAD = """(SELECT count(*) FROM assignment o
             WHERE o.master_id = m.master_id AND o.state IN ('ISSUED', 'ACCEPTED')
               AND (o.slot_to IS NULL OR o.slot_to > now()))"""


async def select_candidates(conn, a) -> list[uuid.UUID]:
    rows = await conn.fetch(
        f"""SELECT m.master_id
              FROM master_projection m
             WHERE m.active
               AND $2 = ANY (m.specializations)
               AND $3 = ANY (m.districts)
               AND NOT EXISTS (SELECT 1 FROM rejected_candidate r
                                WHERE r.assignment_id = $1 AND r.master_id = m.master_id)
             ORDER BY {_LOAD}, m.master_id
             LIMIT {MAX_CANDIDATES}""",
        a["id"],
        a["work_type"],
        a["district"],
    )
    return [r["master_id"] for r in rows]


async def list_masters_for(conn, a) -> list[dict]:
    """Активні майстри для ручного вибору диспетчера: спершу ті, що підходять."""
    rows = await conn.fetch(
        f"""SELECT m.master_id, m.full_name, m.phone, m.specializations, m.districts,
                   ($1 = ANY (m.specializations) AND $2 = ANY (m.districts)) AS matches,
                   {_LOAD} AS active_orders
              FROM master_projection m
             WHERE m.active
             ORDER BY matches DESC, active_orders, m.full_name, m.master_id""",
        a["work_type"],
        a["district"],
    )
    return [{**dict(r), "master_id": str(r["master_id"])} for r in rows]


async def _start_attempt(conn, cfg: SagaConfig, a, attempt: int, candidates: list[uuid.UUID] | None = None):
    """Нова спроба: кандидати → reserve.slot. Немає кандидатів — диспетчеру."""
    if candidates is None:
        candidates = await select_candidates(conn, a)
    if not candidates:
        return await _fail(conn, a, "no_candidates")
    a = await _update(
        conn, a,
        state="PENDING", attempt=attempt, master_id=None,
        slot_state="requested", slot_id=None, slot_from=None, slot_to=None,
        materials_state="none", materials_reservation_id=None,
        after_compensation=None, failure_reason=None, confirm_deadline=None,
    )
    await _emit(conn, a, "reserve.slot", {
        **_ids(a),
        "candidates": [str(c) for c in candidates],
        "window": {"from": iso(a["preferred_from"]), "to": iso(a["preferred_to"])},
        "duration_minutes": cfg.duration_minutes,
    })
    await _step(conn, a, "reserve_slot", "sent", {"candidates": [str(c) for c in candidates]})
    return a


async def _fail(conn, a, reason: str):
    """Автоматичний підбір неможливий: заявка — в чергу диспетчера."""
    a = await _update(conn, a, state="FAILED", failure_reason=reason, after_compensation=None, confirm_deadline=None)
    await conn.execute(
        """INSERT INTO queue_item (assignment_id, priority, reason) VALUES ($1, $2, $3)
           ON CONFLICT (assignment_id) DO UPDATE
              SET priority = EXCLUDED.priority, reason = EXCLUDED.reason, enqueued_at = now(), resolved_at = NULL""",
        a["id"],
        1 if a["urgency"] == "urgent" else 0,
        reason,
    )
    await _emit(conn, a, "assignment.failed", {
        "assignment_id": str(a["id"]), "request_id": str(a["request_id"]), "attempts": a["attempt"], "reason": reason,
    })
    await _step(conn, a, "fail", "succeeded", {"reason": reason})
    return a


# ── компенсація ──────────────────────────────────────────────────────────────


async def _compensate(conn, cfg: SagaConfig, a, after: str):
    """Звільнити все, що запитано чи заброньовано; далі — за after_compensation."""
    release_slot = a["slot_state"] in HELD
    release_materials = a["materials_state"] in HELD
    a = await _update(
        conn, a,
        state="COMPENSATING", after_compensation=after, confirm_deadline=None,
        slot_state="releasing" if release_slot else a["slot_state"],
        materials_state="releasing" if release_materials else a["materials_state"],
    )
    await _cancel_timeouts(conn, a)
    if release_slot:
        await _emit(conn, a, "release.slot", _ref(a))
        await _step(conn, a, "release_slot", "sent", {"reason": after})
    if release_materials:
        await _emit(conn, a, "release.materials", _ref(a))
        await _step(conn, a, "release_materials", "sent")
    if not (release_slot or release_materials):
        return await _after_compensation(conn, cfg, a)
    return a


async def _after_compensation(conn, cfg: SagaConfig, a):
    after = a["after_compensation"]
    if after == "cancel":
        a = await _update(conn, a, state="CANCELLED", after_compensation=None)
        await _step(conn, a, "cancel", "succeeded")
        return a
    if after == "fail":
        return await _fail(conn, a, a["failure_reason"])
    if after == "reassign":
        master = a["reassign_to"]
        a = await _update(conn, a, reassign_to=None)
        return await _start_attempt(conn, cfg, a, a["attempt"] + 1, [master])
    # retry: новий підбір без майстрів, що відмовилися; кількість спроб обмежена.
    if a["attempt"] >= a["max_attempts"]:
        return await _fail(conn, a, "attempts_exhausted")
    return await _start_attempt(conn, cfg, a, a["attempt"] + 1)


async def _current(conn, ref: AttemptRef, step: str, state: str, resource: str | None = None, held: str | None = None):
    """Наряд, якщо подія стосується його поточної спроби й стану; інакше — запис у журнал і None."""
    a = await _locked(conn, ref.assignment_id)
    if a is None:
        return None
    fits = a["state"] == state and a["attempt"] == ref.attempt
    if fits and resource is not None:
        fits = a[resource] == held
    if not fits:
        await _step(conn, a, step, "ignored", {"event_attempt": ref.attempt, "state": a["state"]})
        return None
    return a


# ── події (обробники повідомлень) ────────────────────────────────────────────


async def _lock_request(conn, request_id: uuid.UUID) -> None:
    # До INSERT немає рядка для FOR UPDATE. Створення та скасування
    # мають бачити результат одне одного навіть на різних репліках.
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", str(request_id))


async def request_created(conn, cfg: SagaConfig, p: RequestCreated, correlation_id: str) -> None:
    await _lock_request(conn, p.request_id)
    if await conn.fetchval("SELECT 1 FROM cancelled_request WHERE request_id = $1", p.request_id):
        return  # скасування випередило створення
    a = await conn.fetchrow(
        """INSERT INTO assignment (request_id, correlation_id, work_type, urgency, district, address, description,
                                   preferred_from, preferred_to, state, attempt, max_attempts)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'PENDING', 1, $10)
           ON CONFLICT (request_id) DO NOTHING
           RETURNING *""",
        p.request_id, uuid.UUID(correlation_id), p.work_type, p.urgency, p.district, p.address, p.description,
        p.preferred_window.start, p.preferred_window.end, cfg.max_attempts,
    )
    if a is None:
        return  # та сама заявка вже в роботі (подію надіслано повторно з новим message_id)
    await _start_attempt(conn, cfg, a, 1)


async def slot_reserved(conn, cfg: SagaConfig, p: SlotReserved) -> None:
    a = await _current(conn, p, "reserve_slot", "PENDING", "slot_state", "requested")
    if a is None:
        return
    a = await _update(
        conn, a,
        state="SLOT_RESERVED", master_id=p.master_id, slot_state="reserved", slot_id=p.slot_id,
        slot_from=p.slot.start, slot_to=p.slot.end, materials_state="requested",
    )
    await _step(conn, a, "reserve_slot", "succeeded", {"master_id": str(p.master_id)})
    await _emit(conn, a, "reserve.materials", {**_ids(a), "work_type": a["work_type"], "items": None})
    await _step(conn, a, "reserve_materials", "sent")


async def slot_reservation_failed(conn, cfg: SagaConfig, p: SlotReservationFailed) -> None:
    a = await _current(conn, p, "reserve_slot", "PENDING", "slot_state", "requested")
    if a is None:
        return
    a = await _update(conn, a, slot_state="none")
    await _step(conn, a, "reserve_slot", "failed", {"reason": p.reason})
    await _fail(conn, a, "no_free_slot")


async def materials_reserved(conn, cfg: SagaConfig, p: MaterialsReserved) -> None:
    a = await _current(conn, p, "reserve_materials", "SLOT_RESERVED", "materials_state", "requested")
    if a is None:
        return
    deadline = datetime.now(timezone.utc) + timedelta(seconds=cfg.confirm_timeout_seconds)
    a = await _update(
        conn, a,
        state="ISSUED", materials_state="reserved", materials_reservation_id=p.reservation_id,
        confirm_deadline=deadline,
    )
    await _step(conn, a, "reserve_materials", "succeeded")
    # Celery знаходить прострочені pending; Redis не є джерелом стану таймера.
    await conn.execute(
        "INSERT INTO scheduled_timeout (assignment_id, attempt, fire_at) VALUES ($1, $2, $3)",
        a["id"], a["attempt"], deadline,
    )
    master = await conn.fetchrow("SELECT full_name, phone FROM master_projection WHERE master_id = $1", a["master_id"])
    await _emit(conn, a, "order.issued", {
        **_ids(a),
        "master": {
            "master_id": str(a["master_id"]),
            "full_name": master["full_name"] if master else "",
            "phone": master["phone"] if master else "",
        },
        "slot": {"from": iso(a["slot_from"]), "to": iso(a["slot_to"])},
        "confirm_deadline": iso(deadline),
    })
    await _step(conn, a, "issue", "succeeded", {"master_id": str(a["master_id"])})


async def materials_reservation_failed(conn, cfg: SagaConfig, p: MaterialsReservationFailed) -> None:
    a = await _current(conn, p, "reserve_materials", "SLOT_RESERVED", "materials_state", "requested")
    if a is None:
        return
    # attempt_closed для поточної спроби не буває (її ніхто не закривав); решта — причина для диспетчера.
    reason = p.reason if p.reason != "attempt_closed" else "insufficient_stock"
    a = await _update(conn, a, materials_state="none", failure_reason=reason)
    await _step(conn, a, "reserve_materials", "failed", {"reason": p.reason, "missing": p.missing})
    # Інший майстер не допоможе: звільнити час і передати диспетчеру.
    await _compensate(conn, cfg, a, "fail")


async def resource_released(conn, cfg: SagaConfig, p: AttemptRef, resource: str) -> None:
    column = f"{resource}_state"
    a = await _current(conn, p, f"release_{resource}", "COMPENSATING", column, "releasing")
    if a is None:
        return
    a = await _update(conn, a, **{column: "released"})
    await _step(conn, a, f"release_{resource}", "succeeded")
    if "releasing" not in (a["slot_state"], a["materials_state"]):
        await _after_compensation(conn, cfg, a)


async def request_cancelled(conn, cfg: SagaConfig, p: RequestCancelled) -> None:
    await _lock_request(conn, p.request_id)
    a = await conn.fetchrow("SELECT * FROM assignment WHERE request_id = $1 FOR UPDATE", p.request_id)
    if a is None:
        # request.created ще не дійшло: запам'ятати, щоб сага не почалася.
        await conn.execute(
            "INSERT INTO cancelled_request (request_id) VALUES ($1) ON CONFLICT DO NOTHING", p.request_id
        )
        return
    if a["state"] in ("CANCELLED", "CLOSED"):
        return
    if a["state"] == "FAILED":
        a = await _update(conn, a, state="CANCELLED")
        await conn.execute(
            "UPDATE queue_item SET resolved_at = now() WHERE assignment_id = $1 AND resolved_at IS NULL", a["id"]
        )
        await _step(conn, a, "cancel", "succeeded")
        return
    if a["state"] == "COMPENSATING":
        # Звільнення вже йде — змінюється лише те, чим воно завершиться.
        await _update(conn, a, after_compensation="cancel")
        return
    await _compensate(conn, cfg, a, "cancel")


async def request_closed(conn, p: RequestClosed) -> None:
    a = await conn.fetchrow("SELECT * FROM assignment WHERE request_id = $1 FOR UPDATE", p.request_id)
    if a is None or a["state"] == "CLOSED":
        return
    # Заявки закривають лише роботу, яку майстер прийняв через цей сервіс.
    if a["state"] != "ACCEPTED" or a["master_id"] != p.master_id:
        await _step(conn, a, "close", "ignored", {"state": a["state"]})
        return
    a = await _update(conn, a, state="CLOSED")
    await _step(conn, a, "close", "succeeded")


async def master_updated(conn, p: MasterUpdated) -> None:
    await conn.execute(
        """INSERT INTO master_projection (master_id, version, full_name, phone, specializations, districts, active)
           VALUES ($1, $2, $3, $4, $5, $6, $7)
           ON CONFLICT (master_id) DO UPDATE
              SET version = EXCLUDED.version, full_name = EXCLUDED.full_name, phone = EXCLUDED.phone,
                  specializations = EXCLUDED.specializations, districts = EXCLUDED.districts,
                  active = EXCLUDED.active, updated_at = now()
            WHERE master_projection.version < EXCLUDED.version""",
        p.master_id, p.version, p.full_name, p.phone, list(p.specializations), list(p.districts), p.active,
    )


# ── дії людей (HTTP) ─────────────────────────────────────────────────────────


async def _own_issued(conn, assignment_id: uuid.UUID, master_id: uuid.UUID):
    a = await _locked(conn, assignment_id)
    if a is None:
        raise ApiError(404, "not_found", "Наряд не знайдено")
    if a["master_id"] != master_id:
        raise ApiError(403, "not_your_assignment", "Цей наряд видано не вам")
    if a["state"] != "ISSUED":
        raise ApiError(409, "wrong_state", "Наряд уже не очікує підтвердження")
    if a["confirm_deadline"] <= datetime.now(timezone.utc):
        raise ApiError(409, "confirmation_expired", "Час підтвердження наряду минув")
    return a


async def accept(conn, cfg: SagaConfig, assignment_id: uuid.UUID, master_id: uuid.UUID):
    a = await _own_issued(conn, assignment_id, master_id)
    a = await _update(conn, a, state="ACCEPTED", confirm_deadline=None)
    await _cancel_timeouts(conn, a)
    await _emit(conn, a, "assignment.accepted", {
        **_ids(a), "master_id": str(master_id), "accepted_at": iso(datetime.now(timezone.utc)),
    })
    await _step(conn, a, "accept", "succeeded")
    return a


async def reject(conn, cfg: SagaConfig, assignment_id: uuid.UUID, master_id: uuid.UUID, reason: str):
    a = await _own_issued(conn, assignment_id, master_id)
    await conn.execute(
        """INSERT INTO rejected_candidate (assignment_id, master_id, reason) VALUES ($1, $2, 'rejected')
           ON CONFLICT DO NOTHING""",
        a["id"], master_id,
    )
    await _emit(conn, a, "assignment.rejected", {
        **_ids(a), "master_id": str(master_id), "reason": reason, "occurred_at": iso(datetime.now(timezone.utc)),
    })
    await _step(conn, a, "reject", "succeeded", {"reason": reason})
    return await _compensate(conn, cfg, a, "retry")


async def assign_manually(conn, cfg: SagaConfig, assignment_id: uuid.UUID, master_id: uuid.UUID, dispatcher: uuid.UUID):
    a = await _locked(conn, assignment_id)
    if a is None:
        raise ApiError(404, "not_found", "Наряд не знайдено")
    if a["state"] != "FAILED":
        raise ApiError(409, "wrong_state", "Вручну призначають лише заявку з черги")
    known = await conn.fetchval("SELECT active FROM master_projection WHERE master_id = $1", master_id)
    if not known:
        raise ApiError(422, "unknown_master", "Такого активного майстра немає")
    await conn.execute("UPDATE queue_item SET resolved_at = now() WHERE assignment_id = $1", a["id"])
    a = await _update(conn, a, assigned_by=dispatcher)
    await _step(conn, a, "manual_assign", "succeeded", {"master_id": str(master_id), "dispatcher": str(dispatcher)})
    return await _start_attempt(conn, cfg, a, a["attempt"] + 1, [master_id])


async def expire_confirmation(conn, cfg: SagaConfig, timeout_id: uuid.UUID) -> bool:
    timer = await conn.fetchrow("SELECT * FROM scheduled_timeout WHERE id=$1", timeout_id)
    if timer is None:
        return False
    # Такий самий порядок блокувань, як accept/reject: спочатку наряд, потім таймер.
    a = await _locked(conn, timer["assignment_id"])
    timer = await conn.fetchrow("SELECT *, fire_at<=now() AS due FROM scheduled_timeout WHERE id=$1 FOR UPDATE", timeout_id)
    if timer["status"] != "pending" or not timer["due"]:
        return False
    if a["state"] != "ISSUED" or a["attempt"] != timer["attempt"]:
        await conn.execute("UPDATE scheduled_timeout SET status='cancelled' WHERE id=$1", timeout_id)
        return False
    await conn.execute("UPDATE scheduled_timeout SET status='fired' WHERE id=$1", timeout_id)
    await conn.execute("INSERT INTO rejected_candidate (assignment_id,master_id,reason) VALUES ($1,$2,'expired') ON CONFLICT DO NOTHING",
                       a["id"], a["master_id"])
    await _emit(conn, a, "assignment.expired", {**_ids(a), "master_id": str(a["master_id"]),
                                              "occurred_at": iso(datetime.now(timezone.utc))})
    await _step(conn, a, "expire", "succeeded")
    await _compensate(conn, cfg, a, "retry")
    return True


async def reassign(conn, cfg: SagaConfig, assignment_id: uuid.UUID, master_id: uuid.UUID, dispatcher: uuid.UUID):
    a = await _locked(conn, assignment_id)
    if a is None:
        raise ApiError(404, "not_found", "Наряд не знайдено")
    if a["state"] != "ISSUED":
        raise ApiError(409, "wrong_state", "Перепризначити можна лише непідтверджений наряд")
    if master_id == a["master_id"]:
        raise ApiError(422, "same_master", "Оберіть іншого майстра")
    if not await conn.fetchval("SELECT active FROM master_projection WHERE master_id=$1", master_id):
        raise ApiError(422, "unknown_master", "Такого активного майстра немає")
    await conn.execute("INSERT INTO rejected_candidate (assignment_id,master_id,reason) VALUES ($1,$2,'reassigned') ON CONFLICT DO NOTHING",
                       a["id"], a["master_id"])
    await _emit(conn, a, "assignment.rejected", {**_ids(a), "master_id": str(a["master_id"]),
                                               "reason": "reassigned", "occurred_at": iso(datetime.now(timezone.utc))})
    await _step(conn, a, "manual_assign", "succeeded", {"master_id": str(master_id), "dispatcher": str(dispatcher)})
    a = await _update(conn, a, reassign_to=master_id, assigned_by=dispatcher)
    return await _compensate(conn, cfg, a, "reassign")
