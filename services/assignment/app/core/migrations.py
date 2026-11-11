# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Міграції бази сервісу.

На старті сервіс застосовує нові SQL-файли:
    migrations/core/*.sql   — спільна основа (outbox, processed_message), з шаблону
    migrations/*.sql        — власні таблиці сервісу
у порядку імен файлів (001_…, 002_…). Кожен файл — окрема транзакція;
застосовані записуються в schema_migrations разом із контрольною сумою.
Файл, що вже застосований, не змінюють — нова зміна схеми завжди йде
новим файлом. Змінений застосований файл зупиняє старт сервісу
(MigrationChanged): інакше схема в базі мовчки розійшлася б із файлом.
"""

import hashlib
import logging
from pathlib import Path

import asyncpg

log = logging.getLogger(__name__)

# Ключ advisory lock: два екземпляри сервісу не мігрують одночасно.
LOCK_KEY = 7382001


class MigrationChanged(RuntimeError):
    """Застосований файл міграції змінено після застосування."""


def _checksum(path: Path) -> str:
    # Переводи рядків не рахуються: CRLF/LF залежить від налаштувань git.
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _pending_files(root: Path) -> list[tuple[str, Path]]:
    files = sorted((root / "core").glob("*.sql")) + sorted(root.glob("*.sql"))
    return [(path.relative_to(root).as_posix(), path) for path in files]


async def apply_migrations(pool: asyncpg.Pool, root: Path) -> list[str]:
    """Застосовує нові міграції; повертає версії, застосовані цим викликом."""
    applied_now: list[str] = []
    async with pool.acquire() as conn:
        await conn.execute("SELECT pg_advisory_lock($1)", LOCK_KEY)
        try:
            await conn.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                       version    TEXT PRIMARY KEY,
                       applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
                   )"""
            )
            await conn.execute("ALTER TABLE schema_migrations ADD COLUMN IF NOT EXISTS checksum TEXT")
            done = {r["version"]: r["checksum"] for r in await conn.fetch("SELECT version, checksum FROM schema_migrations")}
            files = [(version, path, _checksum(path)) for version, path in _pending_files(root)]
            # Спершу звірка всіх застосованих, потім — нові файли.
            for version, _, checksum in files:
                if version not in done:
                    continue
                if done[version] is None:
                    # База з часів до контрольних сум: запам'ятовуємо поточний вміст.
                    await conn.execute("UPDATE schema_migrations SET checksum = $2 WHERE version = $1", version, checksum)
                elif done[version] != checksum:
                    raise MigrationChanged(
                        f"Файл міграції {version} змінено після застосування. Поверніть його вміст, "
                        "а зміну схеми оформіть новим файлом."
                    )
            for version, path, checksum in files:
                if version in done:
                    continue
                async with conn.transaction():
                    await conn.execute(path.read_text(encoding="utf-8"))
                    await conn.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES ($1, $2)", version, checksum
                    )
                log.info("застосовано міграцію %s", version)
                applied_now.append(version)
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", LOCK_KEY)
    return applied_now
