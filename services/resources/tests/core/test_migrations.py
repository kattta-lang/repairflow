# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Налаштування, пул, транзакції та міграції."""

from pathlib import Path

import asyncpg
import pytest

from app.core.config import load_settings
from app.core.db import transaction
from app.core.migrations import MigrationChanged, apply_migrations

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"


def write(root, rel, sql):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(sql, encoding="utf-8")


async def test_applies_core_then_service_in_order(pool, tmp_path):
    write(tmp_path, "001_b.sql", "CREATE TABLE b (id INT REFERENCES a(id));")
    write(tmp_path, "core/000_a.sql", "CREATE TABLE a (id INT PRIMARY KEY);")
    applied = await apply_migrations(pool, tmp_path)
    assert applied == ["core/000_a.sql", "001_b.sql"]
    rows = await pool.fetch("SELECT version FROM schema_migrations ORDER BY applied_at, version")
    assert [r["version"] for r in rows] == ["core/000_a.sql", "001_b.sql"]


async def test_second_run_applies_nothing(pool, tmp_path):
    write(tmp_path, "core/000_a.sql", "CREATE TABLE a (id INT);")
    await apply_migrations(pool, tmp_path)
    assert await apply_migrations(pool, tmp_path) == []


async def test_failed_file_rolls_back_and_raises(pool, tmp_path):
    write(tmp_path, "core/000_a.sql", "CREATE TABLE a (id INT);")
    write(tmp_path, "001_bad.sql", "CREATE TABLE half (id INT); SELEC broken;")
    with pytest.raises(asyncpg.PostgresSyntaxError):
        await apply_migrations(pool, tmp_path)
    versions = {r["version"] for r in await pool.fetch("SELECT version FROM schema_migrations")}
    assert versions == {"core/000_a.sql"}
    assert await pool.fetchval("SELECT to_regclass('half')") is None


async def test_changed_applied_file_stops_startup(pool, tmp_path):
    # Зміна вже застосованого файлу інакше мовчки ігнорувалася б: у базі
    # одна схема, у файлі — інша.
    write(tmp_path, "001_a.sql", "CREATE TABLE a (id INT);")
    await apply_migrations(pool, tmp_path)
    write(tmp_path, "001_a.sql", "CREATE TABLE a (id INT, extra TEXT);")
    with pytest.raises(MigrationChanged, match="001_a.sql"):
        await apply_migrations(pool, tmp_path)


async def test_line_endings_are_not_a_change(pool, tmp_path):
    write(tmp_path, "001_a.sql", "CREATE TABLE a (id INT);\n")
    await apply_migrations(pool, tmp_path)
    (tmp_path / "001_a.sql").write_bytes(b"CREATE TABLE a (id INT);\r\n")
    assert await apply_migrations(pool, tmp_path) == []


async def test_checksums_backfilled_for_existing_databases(pool, tmp_path):
    # Бази, створені до контрольних сум: перший старт запам'ятовує поточний вміст.
    await pool.execute(
        "CREATE TABLE schema_migrations (version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
    )
    await pool.execute("CREATE TABLE a (id INT); INSERT INTO schema_migrations (version) VALUES ('001_a.sql')")
    write(tmp_path, "001_a.sql", "CREATE TABLE a (id INT);")
    assert await apply_migrations(pool, tmp_path) == []
    assert await pool.fetchval("SELECT checksum FROM schema_migrations") is not None


async def test_real_core_migrations_create_outbox_columns(pool):
    await apply_migrations(pool, MIGRATIONS)
    columns = {
        r["column_name"]
        for r in await pool.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'outbox'"
        )
    }
    assert {"message_id", "correlation_id", "attempts", "next_attempt_at", "last_error", "failed_at"} <= columns
    assert await pool.fetchval("SELECT to_regclass('processed_message')") is not None


async def test_transaction_rolls_back_on_error(pool):
    await pool.execute("CREATE TABLE t (id INT)")
    with pytest.raises(RuntimeError):
        async with transaction(pool) as conn:
            await conn.execute("INSERT INTO t VALUES (1)")
            raise RuntimeError("стоп")
    assert await pool.fetchval("SELECT count(*) FROM t") == 0


def test_load_settings_defaults_and_required():
    with pytest.raises(KeyError):
        load_settings({"SERVICE_NAME": "x"})
    s = load_settings({"SERVICE_NAME": "x", "DATABASE_URL": "postgresql://u:p@h/db"})
    assert s.rabbitmq_url == ""
    assert s.jwks_url == "http://auth:8000/.well-known/jwks.json"
    assert s.jwt_issuer == "repairflow-auth"
    assert s.jwt_audience == "repairflow"
    assert s.log_level == "info"
    assert s.outbox_poll_seconds == 1.0
    assert s.internal_timeout_seconds == 5.0
