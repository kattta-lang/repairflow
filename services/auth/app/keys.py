"""Ключі підпису access-токенів.

Ключ RS256 генерується на першому старті й зберігається в базі Auth —
секретних файлів на диску немає. Публічна частина віддається за JWKS.
Виведений з ужитку ключ (retired_at) ще добу лишається в JWKS: токени,
підписані ним, доживають свої 15 хвилин.
"""

import json
import secrets
from dataclasses import dataclass
from typing import Any

import asyncpg
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from app.core.security import KeySource

# Ключ advisory lock: два екземпляри не створять два активні ключі.
_LOCK_KEY = 7382002
_VISIBLE = "retired_at IS NULL OR retired_at > now() - interval '1 day'"


@dataclass(frozen=True)
class SigningKey:
    kid: str
    private_key: Any


def _load(row) -> SigningKey:
    private_key = serialization.load_pem_private_key(row["private_pem"].encode(), password=None)
    return SigningKey(kid=row["kid"], private_key=private_key)


async def ensure_signing_key(pool: asyncpg.Pool) -> SigningKey:
    """Активний ключ; якщо його немає — створює новий."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _LOCK_KEY)
            row = await conn.fetchrow(
                "SELECT kid, private_pem FROM signing_key WHERE retired_at IS NULL ORDER BY created_at DESC LIMIT 1"
            )
            if row is not None:
                return _load(row)
            private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            kid = secrets.token_hex(8)
            pem = private_key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            ).decode()
            jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
            jwk.update({"kid": kid, "use": "sig", "alg": "RS256"})
            await conn.execute(
                "INSERT INTO signing_key (kid, private_pem, public_jwk) VALUES ($1, $2, $3::jsonb)",
                kid,
                pem,
                json.dumps(jwk),
            )
            return SigningKey(kid=kid, private_key=private_key)


async def jwks(pool: asyncpg.Pool) -> dict:
    rows = await pool.fetch(f"SELECT public_jwk FROM signing_key WHERE {_VISIBLE} ORDER BY created_at")
    return {"keys": [json.loads(r["public_jwk"]) for r in rows]}


def db_key_source(pool: asyncpg.Pool) -> KeySource:
    """Джерело публічних ключів для перевірки власних токенів Auth — з бази."""

    async def source(kid: str):
        row = await pool.fetchrow(f"SELECT public_jwk FROM signing_key WHERE kid = $1 AND ({_VISIBLE})", kid)
        return RSAAlgorithm.from_jwk(row["public_jwk"]) if row else None

    return source
