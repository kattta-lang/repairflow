"""Тіла повідомлень, які отримує сервіс, — за docs/contracts.md, розділ 5.

Дані з повідомлення не довірені: кожне тіло перевіряється моделлю до
зміни стану. Невідомі поля ігноруються, відсутні обов'язкові — помилка.
"""

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, model_validator

WorkType = Literal["electrical", "plumbing", "appliance"]
Urgency = Literal["normal", "urgent"]
District = Literal[
    "shevchenkivskyi", "kyivskyi", "saltivskyi", "nemyshlianskyi", "industrialnyi",
    "slobidskyi", "osnovianskyi", "kholodnohirskyi", "novobavarskyi",
]


def iso(value: datetime) -> str:
    """Час у повідомленнях і відповідях: ISO 8601 в UTC з Z."""
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Interval(BaseModel):
    start: AwareDatetime = Field(alias="from")
    end: AwareDatetime = Field(alias="to")

    @model_validator(mode="after")
    def _ordered(self):
        if self.end <= self.start:
            raise ValueError("кінець інтервалу має бути пізніше за початок")
        return self


class RequestCreated(BaseModel):
    request_id: UUID
    work_type: WorkType
    urgency: Urgency
    district: District
    address: str = Field(min_length=1)
    description: str = Field(max_length=2000)
    preferred_window: Interval
    created_at: AwareDatetime


class RequestCancelled(BaseModel):
    request_id: UUID
    cancelled_by: Literal["client", "dispatcher"]
    cancelled_at: AwareDatetime


class RequestClosed(BaseModel):
    request_id: UUID
    master_id: UUID
    closed_at: AwareDatetime


class AttemptRef(BaseModel):
    """Пара, за якою Ресурси й Призначення розрізняють спроби підбору."""

    assignment_id: UUID
    attempt: int = Field(ge=1)


class SlotReserved(AttemptRef):
    master_id: UUID
    slot_id: UUID
    slot: Interval


class SlotReservationFailed(AttemptRef):
    reason: Literal["no_free_slot", "attempt_closed"]


class MaterialsReserved(AttemptRef):
    reservation_id: UUID


class MaterialsReservationFailed(AttemptRef):
    reason: Literal["insufficient_stock", "unknown_material", "attempt_closed"]
    missing: list[dict] | None = None


class MasterUpdated(BaseModel):
    master_id: UUID
    version: int = Field(ge=0)
    full_name: str
    phone: str
    specializations: list[WorkType]
    districts: list[District]
    active: bool
