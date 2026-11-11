# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Пул з'єднань і транзакції.

Пул створюється один раз на процес. Будь-яка зміна стану разом із записом
повідомлення в outbox виконується в одній transaction(): або все, або нічого.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg


async def create_pool(dsn: str) -> asyncpg.Pool:
    return await asyncpg.create_pool(dsn, min_size=1, max_size=5)


@asynccontextmanager
async def transaction(pool: asyncpg.Pool) -> AsyncIterator[asyncpg.Connection]:
    async with pool.acquire() as conn:
        async with conn.transaction():
            yield conn
