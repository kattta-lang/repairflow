"""M1: міграції та інваріанти календаря й складу на тимчасових PostgreSQL БД."""

import asyncio
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest

from app.core.app import build_app
from app.core.config import load_settings
from app.core.migrations import apply_migrations

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
START = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
END = START + timedelta(hours=2)
TABLES = {
    "master", "work_schedule", "slot_booking", "material", "work_kit",
    "material_reservation", "material_reservation_item", "closed_attempt",
}


async def insert_row(db, table, **values):
    # Таблиці й колонки задаються лише кодом тестів; дані передаються параметрами.
    columns = ", ".join(values)
    placeholders = ", ".join(f"${index}" for index in range(1, len(values) + 1))
    return await db.fetchrow(
        f"INSERT INTO {table} ({columns}) VALUES ({placeholders}) RETURNING *", *values.values()
    )


async def insert_master(db, **overrides):
    values = {
        "id": uuid4(), "full_name": "Тестовий майстер", "phone": "+380000000000",
        "specializations": ["electrical"], "districts": ["kyivskyi"],
    }
    values.update(overrides)
    return await insert_row(db, "master", **values)


async def insert_booking(db, master_id, **overrides):
    values = {
        "master_id": master_id, "assignment_id": uuid4(), "attempt": 1,
        "request_id": uuid4(), "period": asyncpg.Range(START, END),
    }
    values.update(overrides)
    return await insert_row(db, "slot_booking", **values)


async def insert_material(db, **overrides):
    values = {"name": "Кабель", "unit": "м"}
    values.update(overrides)
    return await insert_row(db, "material", **values)


async def insert_reservation(db, **overrides):
    values = {"assignment_id": uuid4(), "attempt": 1, "request_id": uuid4()}
    values.update(overrides)
    return await insert_row(db, "material_reservation", **values)


async def test_migration_creates_all_tables_and_repeated_run_preserves_data(pool):
    assert await apply_migrations(pool, MIGRATIONS) == [
        "core/000_outbox.sql", "core/001_outbox_delivery.sql", "core/002_outbox_trace.sql", "001_resources.sql"
    ]
    assert await pool.fetchval("SELECT extname FROM pg_extension WHERE extname = 'btree_gist'") == "btree_gist"
    tables = {
        row["tablename"] for row in await pool.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    }
    assert tables == TABLES | {"outbox", "processed_message", "schema_migrations"}
    master = await insert_master(pool)
    material = await insert_material(pool, on_hand=5)
    assert await apply_migrations(pool, MIGRATIONS) == []
    assert await pool.fetchrow("SELECT * FROM master WHERE id = $1", master["id"]) == master
    assert await pool.fetchrow("SELECT * FROM material WHERE id = $1", material["id"]) == material
    checksum = await pool.fetchval("SELECT checksum FROM schema_migrations WHERE version = '001_resources.sql'")
    assert len(checksum) == 64


async def test_master_accepts_contract_values_and_defaults(migrated_pool):
    master = await insert_master(
        migrated_pool,
        specializations=["electrical", "plumbing", "appliance"],
        districts=[
            "shevchenkivskyi", "kyivskyi", "saltivskyi", "nemyshlianskyi",
            "industrialnyi", "slobidskyi", "osnovianskyi", "kholodnohirskyi", "novobavarskyi",
        ],
    )
    assert master["active"] is True and master["version"] == 1
    assert master["created_at"] is not None and master["updated_at"] is not None
    with pytest.raises(asyncpg.UniqueViolationError):
        await insert_master(migrated_pool, id=master["id"])


@pytest.mark.parametrize(("column", "value", "error"), [
    ("full_name", None, asyncpg.NotNullViolationError),
    ("phone", None, asyncpg.NotNullViolationError),
    ("specializations", None, asyncpg.NotNullViolationError),
    ("districts", None, asyncpg.NotNullViolationError),
    ("active", None, asyncpg.NotNullViolationError),
    ("version", None, asyncpg.NotNullViolationError),
    ("version", 0, asyncpg.CheckViolationError),
    ("specializations", ["unknown"], asyncpg.CheckViolationError),
    ("specializations", [None], asyncpg.CheckViolationError),
    ("districts", ["unknown"], asyncpg.CheckViolationError),
    ("districts", [None], asyncpg.CheckViolationError),
])
async def test_master_rejects_invalid_data(migrated_pool, column, value, error):
    with pytest.raises(error):
        await insert_master(migrated_pool, **{column: value})


async def test_schedule_uses_local_time_and_one_row_per_weekday(migrated_pool):
    master = await insert_master(migrated_pool)
    for weekday in range(1, 8):
        row = await insert_row(
            migrated_pool, "work_schedule", master_id=master["id"], weekday=weekday,
            start_time=time(9), end_time=time(18),
        )
        assert row["start_time"] == time(9) and row["start_time"].tzinfo is None
    with pytest.raises(asyncpg.UniqueViolationError):
        await insert_row(
            migrated_pool, "work_schedule", master_id=master["id"], weekday=1,
            start_time=time(10), end_time=time(19),
        )


@pytest.mark.parametrize(("column", "value", "error"), [
    ("weekday", 0, asyncpg.CheckViolationError), ("weekday", 8, asyncpg.CheckViolationError),
    ("end_time", time(9), asyncpg.CheckViolationError),
    ("end_time", time(8), asyncpg.CheckViolationError),
    ("start_time", None, asyncpg.NotNullViolationError),
    ("end_time", None, asyncpg.NotNullViolationError),
])
async def test_schedule_rejects_invalid_day_or_window(migrated_pool, column, value, error):
    master = await insert_master(migrated_pool)
    values = {"master_id": master["id"], "weekday": 1, "start_time": time(9), "end_time": time(18)}
    values[column] = value
    with pytest.raises(error):
        await insert_row(migrated_pool, "work_schedule", **values)


async def test_booking_excludes_overlaps_but_allows_adjacent_periods_and_other_masters(migrated_pool):
    master = await insert_master(migrated_pool)
    first = await insert_booking(migrated_pool, master["id"])
    assert first["period"].lower_inc and not first["period"].upper_inc
    with pytest.raises(asyncpg.ExclusionViolationError):
        await insert_booking(
            migrated_pool, master["id"], period=asyncpg.Range(START + timedelta(hours=1), END + timedelta(hours=1))
        )
    await insert_booking(migrated_pool, master["id"], period=asyncpg.Range(END, END + timedelta(hours=2)))
    other = await insert_master(migrated_pool)
    await insert_booking(migrated_pool, other["id"])
    assert await migrated_pool.fetchval("SELECT count(*) FROM slot_booking") == 3


async def test_released_booking_does_not_block_the_same_period(migrated_pool):
    master = await insert_master(migrated_pool)
    first = await insert_booking(migrated_pool, master["id"])
    await migrated_pool.execute(
        "UPDATE slot_booking SET status = 'released', released_at = now() WHERE id = $1", first["id"]
    )
    await insert_booking(migrated_pool, master["id"])
    await insert_booking(migrated_pool, master["id"], status="released")
    assert await migrated_pool.fetchval("SELECT count(*) FROM slot_booking WHERE status = 'reserved'") == 1


@pytest.mark.parametrize("period", [
    asyncpg.Range(empty=True), asyncpg.Range(START, START),
    asyncpg.Range(None, END), asyncpg.Range(START, None),
    asyncpg.Range(START, END, lower_inc=False), asyncpg.Range(START, END, upper_inc=True),
])
async def test_booking_requires_nonempty_bounded_half_open_period(migrated_pool, period):
    master = await insert_master(migrated_pool)
    with pytest.raises(asyncpg.CheckViolationError):
        await insert_booking(migrated_pool, master["id"], period=period)


@pytest.mark.parametrize(("column", "value", "error"), [
    ("assignment_id", None, asyncpg.NotNullViolationError),
    ("attempt", None, asyncpg.NotNullViolationError), ("attempt", 0, asyncpg.CheckViolationError),
    ("request_id", None, asyncpg.NotNullViolationError),
    ("period", None, asyncpg.NotNullViolationError),
    ("status", None, asyncpg.NotNullViolationError), ("status", "consumed", asyncpg.CheckViolationError),
])
async def test_booking_requires_attempt_and_valid_status(migrated_pool, column, value, error):
    master = await insert_master(migrated_pool)
    with pytest.raises(error):
        await insert_booking(migrated_pool, master["id"], **{column: value})


async def test_booking_is_unique_per_assignment_attempt_even_after_release(migrated_pool):
    master = await insert_master(migrated_pool)
    assignment_id = uuid4()
    await insert_booking(migrated_pool, master["id"], assignment_id=assignment_id, status="released")
    with pytest.raises(asyncpg.UniqueViolationError):
        await insert_booking(migrated_pool, master["id"], assignment_id=assignment_id)
    await insert_booking(migrated_pool, master["id"], assignment_id=assignment_id, attempt=2)


async def test_two_concurrent_overlapping_bookings_cannot_both_commit(migrated_pool):
    """Дві транзакції, а не навантажувальний тест ПЗ4: захист забезпечує EXCLUDE."""
    master = await insert_master(migrated_pool)
    started = asyncio.Event()

    async def competing_reservation():
        async with migrated_pool.acquire() as conn:
            async with conn.transaction():
                started.set()
                await insert_booking(conn, master["id"])

    competing = None
    try:
        async with migrated_pool.acquire() as conn:
            async with conn.transaction():
                await insert_booking(conn, master["id"])
                competing = asyncio.create_task(competing_reservation())
                await asyncio.wait_for(started.wait(), timeout=5)
                # Друга транзакція чекає на незавершену першу, а не створює накладку.
                done, _ = await asyncio.wait([competing], timeout=0.1)
                assert not done
        with pytest.raises(asyncpg.ExclusionViolationError):
            await asyncio.wait_for(competing, timeout=5)
    finally:
        if competing is not None:
            competing.cancel()
            await asyncio.gather(competing, return_exceptions=True)
    assert await migrated_pool.fetchval("SELECT count(*) FROM slot_booking") == 1


@pytest.mark.parametrize(("on_hand", "reserved"), [(-1, 0), (0, -1), (2, 3)])
async def test_material_cannot_have_negative_or_excess_reserved_stock(migrated_pool, on_hand, reserved):
    with pytest.raises(asyncpg.CheckViolationError):
        await insert_material(migrated_pool, on_hand=on_hand, reserved=reserved)


async def test_material_defaults_unique_sku_and_update_guard(migrated_pool):
    empty = await insert_material(migrated_pool)
    assert empty["on_hand"] == empty["reserved"] == 0
    assert empty["updated_at"] is not None
    full = await insert_material(migrated_pool, sku="TEST-CABLE", on_hand=5, reserved=5)
    with pytest.raises(asyncpg.UniqueViolationError):
        await insert_material(migrated_pool, sku=full["sku"])
    with pytest.raises(asyncpg.CheckViolationError):
        await migrated_pool.execute("UPDATE material SET on_hand = on_hand - 1 WHERE id = $1", full["id"])
    assert await migrated_pool.fetchval("SELECT on_hand FROM material WHERE id = $1", full["id"]) == 5


@pytest.mark.parametrize(("column", "value"), [
    ("name", None), ("unit", None), ("on_hand", None), ("reserved", None),
])
async def test_material_required_fields_reject_null(migrated_pool, column, value):
    with pytest.raises(asyncpg.NotNullViolationError):
        await insert_material(migrated_pool, **{column: value})


async def test_work_kit_composite_key_and_contract_work_types(migrated_pool):
    material = await insert_material(migrated_pool)
    for work_type in ("electrical", "plumbing", "appliance"):
        await insert_row(migrated_pool, "work_kit", work_type=work_type, material_id=material["id"], quantity=1)
    with pytest.raises(asyncpg.UniqueViolationError):
        await insert_row(migrated_pool, "work_kit", work_type="electrical", material_id=material["id"], quantity=2)
    with pytest.raises(asyncpg.CheckViolationError):
        await insert_row(migrated_pool, "work_kit", work_type="unknown", material_id=material["id"], quantity=1)


@pytest.mark.parametrize(("column", "value", "error"), [
    ("assignment_id", None, asyncpg.NotNullViolationError),
    ("attempt", 0, asyncpg.CheckViolationError), ("attempt", None, asyncpg.NotNullViolationError),
    ("request_id", None, asyncpg.NotNullViolationError),
    ("status", "unknown", asyncpg.CheckViolationError), ("status", None, asyncpg.NotNullViolationError),
])
async def test_reservation_rejects_invalid_attempt_or_status(migrated_pool, column, value, error):
    with pytest.raises(error):
        await insert_reservation(migrated_pool, **{column: value})


async def test_material_reservation_keys_statuses_and_items(migrated_pool):
    reservation = await insert_reservation(migrated_pool)
    assert reservation["status"] == "reserved" and reservation["closed_at"] is None
    with pytest.raises(asyncpg.UniqueViolationError):
        await insert_reservation(migrated_pool, assignment_id=reservation["assignment_id"])
    await insert_reservation(migrated_pool, assignment_id=reservation["assignment_id"], attempt=2, status="released")
    await insert_reservation(migrated_pool, status="consumed")
    material = await insert_material(migrated_pool)
    values = {"reservation_id": reservation["id"], "material_id": material["id"], "quantity": 2}
    await insert_row(migrated_pool, "material_reservation_item", **values)
    with pytest.raises(asyncpg.UniqueViolationError):
        await insert_row(migrated_pool, "material_reservation_item", **values)


@pytest.mark.parametrize("table", ["work_kit", "material_reservation_item"])
@pytest.mark.parametrize("quantity", [0, -1, None])
async def test_kit_and_reservation_items_require_positive_quantity(migrated_pool, table, quantity):
    material = await insert_material(migrated_pool)
    values = {"material_id": material["id"], "quantity": quantity}
    if table == "work_kit":
        values["work_type"] = "electrical"
    else:
        reservation = await insert_reservation(migrated_pool)
        values["reservation_id"] = reservation["id"]
    error = asyncpg.NotNullViolationError if quantity is None else asyncpg.CheckViolationError
    with pytest.raises(error):
        await insert_row(migrated_pool, table, **values)


async def test_closed_attempt_distinguishes_resource_and_attempt(migrated_pool):
    assignment_id = uuid4()
    for resource in ("slot", "materials"):
        await insert_row(migrated_pool, "closed_attempt", assignment_id=assignment_id, attempt=1, resource=resource)
    await insert_row(migrated_pool, "closed_attempt", assignment_id=assignment_id, attempt=2, resource="slot")
    with pytest.raises(asyncpg.UniqueViolationError):
        await insert_row(migrated_pool, "closed_attempt", assignment_id=assignment_id, attempt=1, resource="slot")


@pytest.mark.parametrize(("column", "value", "error"), [
    ("assignment_id", None, asyncpg.NotNullViolationError),
    ("attempt", 0, asyncpg.CheckViolationError), ("attempt", None, asyncpg.NotNullViolationError),
    ("resource", "unknown", asyncpg.CheckViolationError), ("resource", None, asyncpg.NotNullViolationError),
])
async def test_closed_attempt_rejects_invalid_key(migrated_pool, column, value, error):
    values = {"assignment_id": uuid4(), "attempt": 1, "resource": "slot", column: value}
    with pytest.raises(error):
        await insert_row(migrated_pool, "closed_attempt", **values)


async def test_foreign_keys_reference_only_local_tables_and_reject_missing_parents(migrated_pool):
    material = await insert_material(migrated_pool)
    reservation = await insert_reservation(migrated_pool)
    invalid_rows = [
        ("work_schedule", {"master_id": uuid4(), "weekday": 1, "start_time": time(9), "end_time": time(18)}),
        ("work_kit", {"work_type": "electrical", "material_id": uuid4(), "quantity": 1}),
        ("material_reservation_item", {"reservation_id": uuid4(), "material_id": material["id"], "quantity": 1}),
        ("material_reservation_item", {"reservation_id": reservation["id"], "material_id": uuid4(), "quantity": 1}),
    ]
    for table, values in invalid_rows:
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await insert_row(migrated_pool, table, **values)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await insert_booking(migrated_pool, uuid4())
    foreign_keys = await migrated_pool.fetch(
        """SELECT conrelid::regclass::text AS source, confrelid::regclass::text AS target
           FROM pg_constraint WHERE contype = 'f' AND connamespace = 'public'::regnamespace"""
    )
    assert {(row["source"], row["target"]) for row in foreign_keys} == {
        ("work_schedule", "master"), ("slot_booking", "master"), ("work_kit", "material"),
        ("material_reservation_item", "material_reservation"), ("material_reservation_item", "material"),
    }


async def test_reservation_request_index_supports_closing_work(migrated_pool):
    definition = await migrated_pool.fetchval(
        "SELECT indexdef FROM pg_indexes WHERE schemaname = 'public' AND indexname = 'material_reservation_request_idx'"
    )
    assert "(request_id)" in definition


async def test_application_startup_applies_resources_migration(db_url, test_key_source):
    settings = load_settings({"SERVICE_NAME": "resources", "DATABASE_URL": db_url, "RABBITMQ_URL": ""})
    app = build_app(title="RepairFlow · Ресурси", settings=settings, key_source_factory=lambda s, p: test_key_source)
    async with app.router.lifespan_context(app):
        for table in TABLES:
            assert await app.state.pool.fetchval("SELECT to_regclass($1)", table) is not None
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/health")).status_code == 200
            response = await client.get("/ready")
            assert response.status_code == 200 and response.json()["checks"]["database"] is True
