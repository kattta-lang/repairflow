"""Celery будить таймери; PostgreSQL вирішує, чи спроба ще очікує підтвердження."""

import asyncio
import os
from uuid import UUID

import asyncpg
from celery import Celery

from app.saga import expire_confirmation, load_saga_config

celery = Celery("assignment", broker=os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
celery.conf.update(
    task_default_queue="assignment.timeouts", task_serializer="json", accept_content=["json"],
    task_ignore_result=True, task_acks_late=True, task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1, broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 60},
    beat_schedule={"confirmation-timeouts": {"task": "assignment.dispatch_timeouts", "schedule": 2.0}},
)


async def pending_timeouts():
    conn = await asyncpg.connect(os.environ["DATABASE_URL"], timeout=5, command_timeout=15)
    try:
        return await conn.fetch("SELECT id FROM scheduled_timeout WHERE status='pending' AND fire_at<=now() ORDER BY fire_at LIMIT 100")
    finally:
        await conn.close()


async def fire(timeout_id):
    conn = await asyncpg.connect(os.environ["DATABASE_URL"], timeout=5, command_timeout=15)
    try:
        async with conn.transaction():
            return await expire_confirmation(conn, load_saga_config(), UUID(timeout_id))
    finally:
        await conn.close()


@celery.task(name="assignment.dispatch_timeouts", autoretry_for=(OSError, asyncpg.PostgresError), retry_backoff=True, max_retries=5)
def dispatch_timeouts():
    timers = asyncio.run(pending_timeouts())
    for timer in timers:
        expire_timeout.apply_async(args=[str(timer["id"])], task_id=str(timer["id"]))
    return len(timers)


@celery.task(name="assignment.expire_timeout", autoretry_for=(OSError, asyncpg.PostgresError), retry_backoff=True, max_retries=5)
def expire_timeout(timeout_id):
    return asyncio.run(fire(timeout_id))
