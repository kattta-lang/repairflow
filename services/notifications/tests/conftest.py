# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Спільні фікстури тестів.

Кожен тест працює з власною тимчасовою базою на сервері бази свого
сервісу: вона створюється перед тестом і видаляється після нього, тож
тести не бачать даних один одного й не псують робочу базу.
Фікстури окремого сервісу — у tests/svc/conftest.py.
"""

import os
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest


def _with_database(dsn: str, name: str) -> str:
    return urlunsplit(urlsplit(dsn)._replace(path="/" + name))


@pytest.fixture
async def db_url():
    base = os.environ["DATABASE_URL"]
    name = "test_" + uuid.uuid4().hex
    admin = await asyncpg.connect(_with_database(base, "postgres"))
    await admin.execute(f'CREATE DATABASE "{name}"')
    try:
        yield _with_database(base, name)
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


@pytest.fixture
async def pool(db_url):
    p = await asyncpg.create_pool(db_url, min_size=1, max_size=5)
    yield p
    await p.close()


TEST_KID = "test-key"
ISSUER = "repairflow-auth"
AUDIENCE = "repairflow"


@pytest.fixture(scope="session")
def rsa_key():
    """Тестовий ключ підпису замість ключа Auth."""
    from cryptography.hazmat.primitives.asymmetric import rsa

    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def jwks_doc(rsa_key):
    import json

    from jwt.algorithms import RSAAlgorithm

    jwk = json.loads(RSAAlgorithm.to_jwk(rsa_key.public_key()))
    jwk.update({"kid": TEST_KID, "use": "sig", "alg": "RS256"})
    return {"keys": [jwk]}


@pytest.fixture(scope="session")
def test_key_source(rsa_key):
    """Джерело ключів, що знає лише тестовий ключ."""

    async def source(kid):
        return rsa_key.public_key() if kid == TEST_KID else None

    return source


@pytest.fixture(scope="session")
def make_token(rsa_key):
    """Фабрика токенів, як їх видає Auth; будь-який claim можна перевизначити."""
    import time

    import jwt

    def factory(sub=None, role="client", kid=TEST_KID, **claims):
        now = int(time.time())
        payload = {
            "sub": str(sub or uuid.uuid4()),
            "role": role,
            "iss": ISSUER,
            "aud": AUDIENCE,
            "iat": now,
            "exp": now + 900,
            "jti": uuid.uuid4().hex,
        }
        payload.update(claims)
        return jwt.encode(payload, rsa_key, algorithm="RS256", headers={"kid": kid})

    return factory


MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


@pytest.fixture
async def migrated_pool(pool):
    """Тимчасова база з усіма міграціями сервісу (спільними й власними)."""
    from app.core.migrations import apply_migrations

    await apply_migrations(pool, MIGRATIONS)
    return pool
