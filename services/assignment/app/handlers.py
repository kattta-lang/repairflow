"""Обробники повідомлень: перевірка тіла за контрактом → перехід саги.

Повторну доставку (той самий message_id) відкидає шаблон; запізнілі події
розпізнає сама сага за станом і номером спроби.
"""

from pydantic import BaseModel, ValidationError

from app import saga
from app.core.messaging import Handler, Message, MessageRejected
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
)


def _parse[T: BaseModel](model: type[T], msg: Message) -> T:
    try:
        return model.model_validate(msg.payload)
    except ValidationError as exc:
        raise MessageRejected(f"{msg.routing_key}: {exc.errors(include_url=False, include_input=False)}")


def make_handlers(cfg: saga.SagaConfig) -> dict[str, Handler]:
    async def request_created(conn, msg: Message) -> None:
        await saga.request_created(conn, cfg, _parse(RequestCreated, msg), msg.correlation_id)

    async def request_cancelled(conn, msg: Message) -> None:
        await saga.request_cancelled(conn, cfg, _parse(RequestCancelled, msg))

    async def request_closed(conn, msg: Message) -> None:
        await saga.request_closed(conn, _parse(RequestClosed, msg))

    async def slot_reserved(conn, msg: Message) -> None:
        await saga.slot_reserved(conn, cfg, _parse(SlotReserved, msg))

    async def slot_reservation_failed(conn, msg: Message) -> None:
        await saga.slot_reservation_failed(conn, cfg, _parse(SlotReservationFailed, msg))

    async def slot_released(conn, msg: Message) -> None:
        await saga.resource_released(conn, cfg, _parse(AttemptRef, msg), "slot")

    async def materials_reserved(conn, msg: Message) -> None:
        await saga.materials_reserved(conn, cfg, _parse(MaterialsReserved, msg))

    async def materials_reservation_failed(conn, msg: Message) -> None:
        await saga.materials_reservation_failed(conn, cfg, _parse(MaterialsReservationFailed, msg))

    async def materials_released(conn, msg: Message) -> None:
        await saga.resource_released(conn, cfg, _parse(AttemptRef, msg), "materials")

    async def master_updated(conn, msg: Message) -> None:
        await saga.master_updated(conn, _parse(MasterUpdated, msg))

    return {
        "request.created": request_created,
        "request.cancelled": request_cancelled,
        "request.closed": request_closed,
        "slot.reserved": slot_reserved,
        "slot.reservation_failed": slot_reservation_failed,
        "slot.released": slot_released,
        "materials.reserved": materials_reserved,
        "materials.reservation_failed": materials_reservation_failed,
        "materials.released": materials_released,
        "master.updated": master_updated,
    }
