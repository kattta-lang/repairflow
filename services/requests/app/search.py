"""Пошук диспетчера та знеособлена історія за точною нормалізованою адресою."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.models import District, WorkType
from app.service import address_key, card


class RequestQuery(BaseModel):
    model_config = {"extra": "forbid"}

    q: str | None = Field(default=None, max_length=200)
    status: Literal["new", "assigned", "in_progress", "closed", "cancelled"] | None = None
    work_type: WorkType | None = None
    district: District | None = None
    master_id: UUID | None = None
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=100000)
    sort: Literal["created_at", "updated_at"] = "created_at"
    order: Literal["asc", "desc"] = "desc"

    @field_validator("q")
    @classmethod
    def trim_query(cls, value):
        return value.strip() or None if value is not None else None


class AddressQuery(BaseModel):
    model_config = {"extra": "forbid"}

    address: str = Field(min_length=1, max_length=1000)
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=100000)

    @field_validator("address")
    @classmethod
    def usable_address(cls, value):
        if not address_key(value):
            raise ValueError("Адреса має містити літери або цифри")
        return value


async def page(pool, query: RequestQuery | AddressQuery):
    values, clauses = [], []

    def where(column, value):
        values.append(value)
        clauses.append(f"{column} = ${len(values)}")

    if isinstance(query, AddressQuery):
        where("address_key", address_key(query.address))
        columns = "id,work_type,urgency,district,status,created_at,updated_at,closed_at"
        sort, order = "created_at", "DESC"
    else:
        for name in ("status", "work_type", "district", "master_id"):
            if (value := getattr(query, name)) is not None:
                where(name, value)
        if query.q:
            escaped = query.q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            values.append(f"%{escaped}%")
            param = f"${len(values)}"
            clauses.append(f"(address ILIKE {param} OR description ILIKE {param})")
        columns = "*"
        sort, order = query.sort, query.order.upper()
    predicate = " AND ".join(clauses) or "TRUE"
    async with pool.acquire() as conn:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            total = await conn.fetchval(f"SELECT count(*) FROM request WHERE {predicate}", *values)
            rows = await conn.fetch(
                f"SELECT {columns} FROM request WHERE {predicate} ORDER BY {sort} {order},id {order} "
                f"LIMIT ${len(values)+1} OFFSET ${len(values)+2}", *values, query.limit, query.offset,
            )
    # В історії немає контактів, client_id, тексту проблеми чи даних майстра.
    items = [dict(row) for row in rows] if isinstance(query, AddressQuery) else [card(row) for row in rows]
    return {"items": items, "total": total, "limit": query.limit, "offset": query.offset}
