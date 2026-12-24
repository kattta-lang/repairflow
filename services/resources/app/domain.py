"""Чиста логіка M7: варіанти часу та перевірка комплекту без БД."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

KYIV = ZoneInfo("Europe/Kyiv")
MAX_SEARCH = timedelta(days=14)
STEP = timedelta(minutes=30)


@dataclass(frozen=True)
class Candidate:
    id: UUID
    active: bool
    schedule: dict[int, tuple[time, time]]
    bookings: tuple[tuple[datetime, datetime], ...] = ()


def slot_options(candidates: list[Candidate], start: datetime, end: datetime, duration: int,
                 earliest: datetime | None = None):
    """Найраніше серед усіх; порядок кандидатів розв'язує лише нічию."""
    if start.tzinfo is None or end.tzinfo is None or end <= start or duration <= 0:
        raise ValueError("Потрібні додатна тривалість та впорядкований інтервал із часовим поясом")
    start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    # Власна межа: Ресурси не покладаються на перевірку довжини вікна у видавця.
    end = min(end, start + MAX_SEARCH)
    # Вікно могло частково минути (повторна спроба, ручне призначення):
    # пропускаємо кроки, що починаються раніше за earliest.
    if earliest is not None and earliest > start:
        start += -((start - earliest) // STEP) * STEP
    options = []
    current = start
    length = timedelta(minutes=duration)
    while current + length <= end:
        finish = current + length
        local_start, local_end = current.astimezone(KYIV), finish.astimezone(KYIV)
        for rank, candidate in enumerate(candidates):
            hours = candidate.schedule.get(local_start.isoweekday())
            if not candidate.active or not hours or local_start.date() != local_end.date():
                continue
            if local_start.time() < hours[0] or local_end.time() > hours[1]:
                continue
            if any(current < b_end and b_start < finish for b_start, b_end in candidate.bookings):
                continue
            options.append((current, rank, candidate.id, finish))
        current += STEP
    return sorted(options, key=lambda option: (option[0], option[1]))


def quantities(items) -> dict[UUID, int]:
    result = {}
    for item in items:
        material_id, quantity = item["material_id"], item["quantity"]
        if type(quantity) is not int or quantity <= 0:
            raise ValueError("Кількість матеріалу має бути додатним цілим числом")
        result[material_id] = result.get(material_id, 0) + quantity
    return result


def stock_shortage(wanted: dict[UUID, int], stock: dict[UUID, tuple[int, int]]):
    """Повертає повний дефіцит; не змінює передані залишки."""
    missing = []
    unknown = any(key not in stock for key in wanted)
    for key, quantity in wanted.items():
        on_hand, reserved = stock.get(key, (0, 0))
        available = on_hand - reserved
        if key not in stock or quantity > available:
            missing.append({"material_id": str(key), "requested": quantity, "available": available})
    return ("unknown_material" if unknown else "insufficient_stock" if missing else None), missing
