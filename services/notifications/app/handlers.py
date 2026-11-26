"""Зберігає подію без адрес, контактів або тексту проблеми."""

from uuid import UUID

from pydantic import BaseModel, Field, ValidationError

from app.core.messaging import MessageRejected

TITLES = {"request.created": "Заявку створено", "order.issued": "Видано наряд",
          "assignment.accepted": "Майстер прийняв наряд", "assignment.rejected": "Майстер відмовився",
          "assignment.expired": "Час підтвердження минув", "assignment.failed": "Потрібна допомога диспетчера",
          "request.cancelled": "Заявку скасовано", "request.closed": "Роботу завершено"}


class Master(BaseModel):
    master_id: UUID


class Event(BaseModel):
    request_id: UUID
    attempt: int = Field(default=0, ge=0)
    master_id: UUID | None = None
    master: Master | None = None


async def record(conn, message):
    try:
        body = Event.model_validate(message.payload)
    except ValidationError as exc:
        raise MessageRejected("Невалідне сповіщення") from exc
    master = body.master.master_id if body.master else body.master_id
    await conn.execute("""INSERT INTO notification (id,request_id,attempt,event_type,master_id,correlation_id)
        VALUES ($1,$2,$3,$4,$5,$6) ON CONFLICT DO NOTHING""", message.message_id, body.request_id,
        body.attempt, message.routing_key, master, UUID(message.correlation_id))


HANDLERS = {key: record for key in TITLES}
