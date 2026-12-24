"""Зберігає подію без адрес, контактів або тексту проблеми."""

from uuid import UUID

from pydantic import AliasChoices, BaseModel, Field, ValidationError

from app.core.messaging import MessageRejected

TITLES = {"request.created": "Заявку створено", "order.issued": "Видано наряд",
          "assignment.accepted": "Майстер прийняв наряд", "assignment.rejected": "Наряд передається іншому майстру",
          "assignment.expired": "Час підтвердження минув", "assignment.failed": "Потрібна допомога диспетчера",
          "request.cancelled": "Заявку скасовано", "request.closed": "Роботу завершено"}


class Master(BaseModel):
    master_id: UUID


class Event(BaseModel):
    request_id: UUID
    # assignment.failed за контрактом називає це поле attempts.
    attempt: int = Field(default=0, ge=0, validation_alias=AliasChoices("attempt", "attempts"))
    master_id: UUID | None = None
    master: Master | None = None


async def record(conn, message):
    try:
        body = Event.model_validate(message.payload)
    except ValidationError as exc:
        raise MessageRejected("Невалідне сповіщення") from exc
    master = body.master.master_id if body.master else body.master_id
    # Події однієї заявки можуть надійти одночасно на різні репліки.
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", str(body.request_id))
    await conn.execute("""INSERT INTO notification (id,request_id,attempt,event_type,master_id,correlation_id)
        VALUES ($1,$2,$3,$4,$5,$6) ON CONFLICT DO NOTHING""", message.message_id, body.request_id,
        body.attempt, message.routing_key, master, UUID(message.correlation_id))
    # Скасування може випередити видачу наряду або відмову. Перераховуємо
    # адресата за останньою спробою, без повернення до попереднього майстра.
    await conn.execute("""
        UPDATE notification SET master_id = (
            SELECT CASE WHEN event_type IN ('order.issued','assignment.accepted') THEN master_id END
              FROM notification
             WHERE request_id=$1 AND event_type IN ('order.issued','assignment.accepted',
                   'assignment.rejected','assignment.expired','assignment.failed')
             ORDER BY attempt DESC, (event_type IN ('assignment.rejected','assignment.expired','assignment.failed')) DESC,
                      (event_type='assignment.accepted') DESC
             LIMIT 1
        ) WHERE request_id=$1 AND event_type='request.cancelled'
    """, body.request_id)


HANDLERS = {key: record for key in TITLES}
