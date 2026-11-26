"""A1: схема заявок на справжній PostgreSQL, ізольована база на кожен тест."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest

from app.core.app import build_app
from app.core.config import load_settings
from app.core.migrations import apply_migrations

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
WINDOW_START = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
WINDOW_END = WINDOW_START + timedelta(hours=4)
STATUSES = ("new", "assigned", "in_progress", "closed", "cancelled")
DISTRICTS = (
    "shevchenkivskyi", "kyivskyi", "saltivskyi", "nemyshlianskyi",
    "industrialnyi", "slobidskyi", "osnovianskyi", "kholodnohirskyi", "novobavarskyi",
)


async def insert_request(pool, **overrides):
    data = {
        "id": uuid4(),
        "client_id": uuid4(),
        "correlation_id": uuid4(),
        "work_type": "electrical",
        "urgency": "normal",
        "district": "kyivskyi",
        "address": "вул. Тестова, 1",
        "address_key": "вул тестова 1",
        "description": "Не працює освітлення",
        "contact_phone": "+380000000000",
        "preferred_from": WINDOW_START,
        "preferred_to": WINDOW_END,
        "status": "new",
    }
    data.update(overrides)
    # Назви колонок надходять лише з коду тестів; значення — через параметри SQL.
    columns = ", ".join(data)
    placeholders = ", ".join(f"${index}" for index in range(1, len(data) + 1))
    return await pool.fetchrow(
        f"INSERT INTO request ({columns}) VALUES ({placeholders}) RETURNING *", *data.values()
    )


async def insert_history(pool, request_id, **overrides):
    data = {
        "request_id": request_id,
        "from_status": None,
        "to_status": "new",
        "reason": "created",
        "actor": "client",
        "correlation_id": uuid4(),
    }
    data.update(overrides)
    columns = ", ".join(data)
    placeholders = ", ".join(f"${index}" for index in range(1, len(data) + 1))
    return await pool.fetchrow(
        f"INSERT INTO request_history ({columns}) VALUES ({placeholders}) RETURNING *", *data.values()
    )


async def test_migration_is_recorded_and_second_run_preserves_data(migrated_pool):
    row = await insert_request(migrated_pool)
    history = await insert_history(migrated_pool, row["id"])
    versions = {
        r["version"]: r["checksum"]
        for r in await migrated_pool.fetch("SELECT version, checksum FROM schema_migrations")
    }
    assert set(versions) == {
        "core/000_outbox.sql", "core/001_outbox_delivery.sql", "core/002_outbox_trace.sql",
        "001_requests.sql", "002_request_attempt_state.sql"
    }
    assert all(len(checksum) == 64 for checksum in versions.values())
    assert await apply_migrations(migrated_pool, MIGRATIONS) == []
    assert await migrated_pool.fetchrow("SELECT * FROM request WHERE id = $1", row["id"]) == row
    assert await migrated_pool.fetchrow("SELECT * FROM request_history WHERE id = $1", history["id"]) == history
    assert await migrated_pool.fetchval("SELECT to_regclass('outbox')") is not None
    assert await migrated_pool.fetchval("SELECT to_regclass('processed_message')") is not None
    assert await migrated_pool.fetchval("SELECT to_regclass('work_type_norm')") is None


async def test_request_columns_and_defaults_follow_documented_schema(migrated_pool):
    row = await insert_request(migrated_pool)
    assert set(row.keys()) == {
        "id", "client_id", "correlation_id", "work_type", "urgency", "district",
        "address", "address_key", "description", "contact_name", "contact_phone",
        "preferred_from", "preferred_to", "status", "escalated", "escalation_reason",
        "assignment_id", "attempt", "master_id", "master_name", "master_phone",
        "slot_from", "slot_to", "cancelled_by", "created_at", "updated_at", "closed_at",
        "attempt_finished", "order_received",
    }
    assert row["escalated"] is False
    assert row["attempt"] == 0
    assert row["created_at"] is not None and row["created_at"].utcoffset() == timedelta(0)
    assert row["updated_at"] is not None and row["updated_at"].utcoffset() == timedelta(0)
    for column in (
        "contact_name", "escalation_reason", "assignment_id", "master_id", "master_name",
        "master_phone", "slot_from", "slot_to", "cancelled_by", "closed_at",
    ):
        assert row[column] is None


@pytest.mark.parametrize("column", [
    "id", "client_id", "correlation_id", "work_type", "urgency", "district",
    "address", "address_key", "description", "contact_phone", "preferred_from",
    "preferred_to", "status", "escalated", "attempt", "created_at", "updated_at",
])
async def test_request_required_fields_reject_null(migrated_pool, column):
    with pytest.raises(asyncpg.NotNullViolationError):
        await insert_request(migrated_pool, **{column: None})


@pytest.mark.parametrize(("column", "value"), [
    ("work_type", "unknown"), ("urgency", "critical"), ("district", "unknown"),
    ("status", "pending"), ("cancelled_by", "master"),
    ("escalation_reason", "unknown"), ("attempt", -1), ("description", "я" * 2001),
    ("preferred_to", WINDOW_START),
    ("preferred_to", WINDOW_START - timedelta(seconds=1)),
])
async def test_request_rejects_values_outside_contract(migrated_pool, column, value):
    with pytest.raises(asyncpg.CheckViolationError):
        await insert_request(migrated_pool, **{column: value})


async def test_request_accepts_contract_values_and_description_boundary(migrated_pool):
    for column, values in (
        ("work_type", ("electrical", "plumbing", "appliance")),
        ("urgency", ("normal", "urgent")),
        ("district", DISTRICTS),
        ("status", STATUSES),
        ("cancelled_by", ("client", "dispatcher")),
        ("escalation_reason", (
            "no_candidates", "no_free_slot", "attempts_exhausted",
            "insufficient_stock", "unknown_material",
        )),
    ):
        for value in values:
            row = await insert_request(migrated_pool, **{column: value})
            assert row[column] == value
    row = await insert_request(migrated_pool, description="я" * 2000)
    assert len(row["description"]) == 2000


async def test_request_primary_key_rejects_duplicate(migrated_pool):
    row = await insert_request(migrated_pool)
    with pytest.raises(asyncpg.UniqueViolationError):
        await insert_request(migrated_pool, id=row["id"])


async def test_assignment_data_can_arrive_after_acceptance(migrated_pool):
    # Правило доставки з розділу 2: accepted може випередити order.issued.
    row = await insert_request(
        migrated_pool, status="in_progress", assignment_id=uuid4(), master_id=uuid4(), attempt=1
    )
    assert row["master_name"] is None and row["slot_from"] is None
    await migrated_pool.execute(
        """UPDATE request SET master_name = $2, master_phone = $3, slot_from = $4, slot_to = $5
           WHERE id = $1""",
        row["id"], "Тестовий майстер", "+380000000001", WINDOW_START, WINDOW_END,
    )
    assert await migrated_pool.fetchval("SELECT status FROM request WHERE id = $1", row["id"]) == "in_progress"


async def test_history_records_creation_and_changes_without_status_transition(migrated_pool):
    row = await insert_request(migrated_pool)
    created = await insert_history(migrated_pool, row["id"], actor_id=row["client_id"])
    ignored = await insert_history(
        migrated_pool, row["id"], from_status="new", reason="ignored", actor="assignment",
        message_id=uuid4(), detail='{"attempt": 0}',
    )
    escalated = await insert_history(
        migrated_pool, row["id"], from_status="new", reason="escalated", actor="assignment"
    )
    assert created["id"] < ignored["id"] < escalated["id"]
    assert created["from_status"] is None
    assert created["message_id"] is None and created["detail"] is None
    assert created["created_at"] is not None
    assert ignored["actor_id"] is None
    assert ignored["from_status"] == ignored["to_status"] == "new"
    assert await migrated_pool.fetchval("SELECT count(*) FROM request_history") == 3


@pytest.mark.parametrize("column", ["request_id", "reason", "actor", "correlation_id", "created_at"])
async def test_history_required_fields_reject_null(migrated_pool, column):
    row = await insert_request(migrated_pool)
    data = {"request_id": row["id"], column: None}
    with pytest.raises(asyncpg.NotNullViolationError):
        await insert_history(migrated_pool, **data)


@pytest.mark.parametrize(("column", "value"), [
    ("from_status", "unknown"), ("to_status", "unknown"),
    ("reason", "unknown"), ("actor", "resources"),
])
async def test_history_rejects_unknown_status_reason_or_actor(migrated_pool, column, value):
    row = await insert_request(migrated_pool)
    with pytest.raises(asyncpg.CheckViolationError):
        await insert_history(migrated_pool, row["id"], **{column: value})


async def test_history_accepts_documented_reasons_and_actors(migrated_pool):
    row = await insert_request(migrated_pool)
    for reason in (
        "created", "order_issued", "accepted", "rejected", "expired",
        "escalated", "closed", "cancelled", "ignored",
    ):
        history = await insert_history(migrated_pool, row["id"], reason=reason)
        assert history["reason"] == reason
    for actor in ("client", "master", "dispatcher", "assignment"):
        history = await insert_history(migrated_pool, row["id"], actor=actor)
        assert history["actor"] == actor


async def test_history_foreign_key_requires_local_request_and_preserves_history(migrated_pool):
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await insert_history(migrated_pool, uuid4())
    row = await insert_request(migrated_pool)
    await insert_history(migrated_pool, row["id"])
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await migrated_pool.execute("DELETE FROM request WHERE id = $1", row["id"])
    assert await migrated_pool.fetchval("SELECT count(*) FROM request_history") == 1
    foreign_keys = await migrated_pool.fetch(
        """SELECT conrelid::regclass::text AS source, confrelid::regclass::text AS target
           FROM pg_constraint WHERE contype = 'f'
             AND conrelid IN ('request'::regclass, 'request_history'::regclass)"""
    )
    assert [(key["source"], key["target"]) for key in foreign_keys] == [("request_history", "request")]


async def test_indexes_support_documented_queries(migrated_pool):
    indexes = {
        row["indexname"]: row["indexdef"]
        for row in await migrated_pool.fetch(
            "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'"
        )
    }
    assert "(client_id, created_at DESC)" in indexes["request_client_created_idx"]
    assert "(status, district, work_type)" in indexes["request_dispatcher_filters_idx"]
    assert "(address_key)" in indexes["request_address_key_idx"]
    assert "(request_id, created_at)" in indexes["request_history_request_created_idx"]
    master_index = indexes["request_active_master_idx"]
    assert "(master_id)" in master_index and "WHERE" in master_index
    assert "'assigned'" in master_index and "'in_progress'" in master_index
    assert "'closed'" not in master_index


async def test_application_startup_applies_service_migration(db_url, test_key_source):
    settings = load_settings({"SERVICE_NAME": "requests", "DATABASE_URL": db_url, "RABBITMQ_URL": ""})
    app = build_app(title="RepairFlow · Заявки", settings=settings, key_source_factory=lambda s, p: test_key_source)
    async with app.router.lifespan_context(app):
        assert await app.state.pool.fetchval("SELECT to_regclass('request')") is not None
        assert await app.state.pool.fetchval("SELECT to_regclass('request_history')") is not None
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/health")).status_code == 200
            response = await client.get("/ready")
            assert response.status_code == 200
            assert response.json()["checks"]["database"] is True
