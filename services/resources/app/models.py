"""Валідація API й команд за спільним контрактом."""

from datetime import datetime, time, timezone
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

WorkType = Literal["electrical", "plumbing", "appliance"]
District = Literal[
    "shevchenkivskyi", "kyivskyi", "saltivskyi", "nemyshlianskyi", "industrialnyi",
    "slobidskyi", "osnovianskyi", "kholodnohirskyi", "novobavarskyi",
]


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


class MasterData(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)
    phone: str = Field(min_length=1, max_length=50)
    specializations: list[WorkType]
    districts: list[District]
    active: bool = True

    @field_validator("full_name", "phone")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("Поле не може бути порожнім")
        return value.strip()


class NewMaster(MasterData):
    id: UUID


class PatchMaster(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    phone: str | None = Field(default=None, min_length=1, max_length=50)
    specializations: list[WorkType] | None = None
    districts: list[District] | None = None
    active: bool | None = None

    @field_validator("full_name", "phone")
    @classmethod
    def not_blank(cls, value):
        if value is not None and not value.strip():
            raise ValueError("Поле не може бути порожнім")
        return value.strip() if value is not None else value

    @model_validator(mode="after")
    def no_null(self):
        if not self.model_fields_set or any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("Задайте хоча б одне непорожнє поле")
        return self


class Day(BaseModel):
    weekday: int = Field(ge=1, le=7, strict=True)
    start_time: time
    end_time: time

    @model_validator(mode="after")
    def ordered(self):
        if self.start_time.tzinfo or self.end_time.tzinfo or self.end_time <= self.start_time:
            raise ValueError("Графік задається місцевим часом: кінець пізніше за початок")
        return self


class Schedule(BaseModel):
    days: list[Day] = Field(max_length=7)

    @model_validator(mode="after")
    def unique_days(self):
        if len({day.weekday for day in self.days}) != len(self.days):
            raise ValueError("День тижня не може повторюватися")
        return self


class NewMaterial(BaseModel):
    sku: str | None = Field(default=None, min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    unit: str = Field(min_length=1, max_length=50)
    on_hand: int = Field(default=0, ge=0, le=2147483647, strict=True)

    @field_validator("name", "unit", "sku")
    @classmethod
    def not_blank(cls, value):
        if value is not None and not value.strip():
            raise ValueError("Поле не може бути порожнім")
        return value.strip() if value is not None else value


class Receipt(BaseModel):
    quantity: int = Field(gt=0, le=2147483647, strict=True)


class Item(BaseModel):
    material_id: UUID
    quantity: int = Field(gt=0, le=2147483647, strict=True)


class Kit(BaseModel):
    items: list[Item]


class Attempt(BaseModel):
    assignment_id: UUID
    attempt: int = Field(ge=1, strict=True)


class ReserveSlot(Attempt):
    request_id: UUID
    candidates: list[UUID] = Field(min_length=1, max_length=10)
    window: Interval
    duration_minutes: int = Field(gt=0, strict=True)


class ReserveMaterials(Attempt):
    request_id: UUID
    work_type: WorkType
    items: list[Item] | None = None


class RequestClosed(BaseModel):
    request_id: UUID
    master_id: UUID
    closed_at: AwareDatetime
