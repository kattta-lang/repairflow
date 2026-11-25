"""Публічні вхідні дані й повідомлення за контрактом RepairFlow."""

from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

WorkType = Literal["electrical", "plumbing", "appliance"]
District = Literal[
    "shevchenkivskyi", "kyivskyi", "saltivskyi", "nemyshlianskyi", "industrialnyi",
    "slobidskyi", "osnovianskyi", "kholodnohirskyi", "novobavarskyi",
]


MAX_WINDOW = timedelta(days=14)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class Interval(BaseModel):
    start: AwareDatetime = Field(alias="from")
    end: AwareDatetime = Field(alias="to")

    @model_validator(mode="after")
    def ordered(self):
        if self.end <= self.start:
            raise ValueError("Кінець інтервалу має бути пізніше за початок")
        return self


class CreateRequest(BaseModel):
    work_type: WorkType
    urgency: Literal["normal", "urgent"] = "normal"
    district: District
    address: str = Field(min_length=1, max_length=1000)
    description: str = Field(min_length=1, max_length=2000)
    contact_name: str | None = Field(default=None, max_length=200)
    contact_phone: str = Field(min_length=1, max_length=50)
    preferred_window: Interval

    @field_validator("address", "description", "contact_phone")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("Поле не може бути порожнім")
        return value.strip()

    @field_validator("preferred_window")
    @classmethod
    def window_not_too_long(cls, value):
        # Ресурси перебирають вікно кроками по 30 хвилин: необмежене вікно блокує сервіс.
        if value.end - value.start > MAX_WINDOW:
            raise ValueError(f"Бажане вікно не може бути довшим за {MAX_WINDOW.days} діб")
        return value


class Attempt(BaseModel):
    request_id: UUID
    assignment_id: UUID
    attempt: int = Field(ge=1, strict=True)


class MasterCopy(BaseModel):
    master_id: UUID
    full_name: str = Field(min_length=1)
    phone: str = Field(min_length=1)


class OrderIssued(Attempt):
    master: MasterCopy
    slot: Interval
    confirm_deadline: AwareDatetime


class Accepted(Attempt):
    master_id: UUID
    accepted_at: AwareDatetime


class Rejected(Attempt):
    master_id: UUID
    occurred_at: AwareDatetime
    reason: str | None = Field(default=None, max_length=500)


class Failed(BaseModel):
    request_id: UUID
    assignment_id: UUID
    attempts: int = Field(ge=0, strict=True)
    reason: Literal["no_candidates", "no_free_slot", "attempts_exhausted", "insufficient_stock", "unknown_material"]
