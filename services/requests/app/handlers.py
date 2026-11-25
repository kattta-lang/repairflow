"""Події Assignment: блокування заявки, чиста модель, історія в одній транзакції."""

from pydantic import ValidationError

from app import models, service, status
from app.core.messaging import Message, MessageRejected

MODELS = {
    "order.issued": models.OrderIssued,
    "assignment.accepted": models.Accepted,
    "assignment.rejected": models.Rejected,
    "assignment.expired": models.Rejected,
    "assignment.failed": models.Failed,
}


async def on_event(conn, msg: Message):
    try:
        body = MODELS[msg.routing_key].model_validate(msg.payload)
    except ValidationError as exc:
        raise MessageRejected(str(exc.errors(include_input=False))) from exc
    row = await conn.fetchrow("SELECT * FROM request WHERE id=$1 FOR UPDATE", body.request_id)
    if row is None:
        raise MessageRejected("Заявку не знайдено")
    attempt = body.attempts if isinstance(body, models.Failed) else body.attempt
    previous = service.state(row)
    transition = status.apply_event(previous, msg.routing_key, attempt=attempt,
                                    failure_reason=body.reason if isinstance(body, models.Failed) else None)
    # Повідомлення тієї самої спроби не може підмінити наряд чи майстра.
    master_id = body.master.master_id if isinstance(body, models.OrderIssued) else getattr(body, "master_id", None)
    mismatch = attempt == row["attempt"] and (
        row["assignment_id"] is not None and row["assignment_id"] != body.assignment_id
        or master_id is not None and row["master_id"] is not None and row["master_id"] != master_id
    )
    if mismatch:
        transition = status.Transition(previous, "ignored")
    detail = {"event": msg.routing_key, "attempt": attempt}
    if mismatch:
        detail["ignored_reason"] = "assignment_mismatch"
    if getattr(body, "reason", None):
        detail["reason"] = body.reason
    if not transition.ignored:
        new = transition.state
        assignment_id = body.assignment_id
        master, name, phone = row["master_id"], row["master_name"], row["master_phone"]
        start, end = row["slot_from"], row["slot_to"]
        if transition.clear_assignment:
            master = name = phone = start = end = None
        if isinstance(body, models.Accepted):
            master = body.master_id
        if transition.copy_assignment:
            master, name, phone = body.master.master_id, body.master.full_name, body.master.phone
            start, end = body.slot.start, body.slot.end
        await conn.execute(
            """UPDATE request SET status=$2,attempt=$3,attempt_finished=$4,order_received=$5,
               escalated=$6,escalation_reason=$7,assignment_id=$8,master_id=$9,master_name=$10,
               master_phone=$11,slot_from=$12,slot_to=$13,updated_at=now() WHERE id=$1""",
            row["id"], new.status.value, new.attempt, new.attempt_finished, new.order_received,
            new.escalated, new.escalation_reason, assignment_id, master, name, phone, start, end,
        )
    await service.history(conn, row, transition, "assignment", message_id=msg.message_id, detail=detail)


HANDLERS = {key: on_event for key in MODELS}
