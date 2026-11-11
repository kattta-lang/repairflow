"""Access-токени RepairFlow.

JWT RS256: sub — ідентифікатор користувача, role — роль, iss/aud — щоб
токен іншої системи не пройшов перевірку. Живе 15 хвилин.
"""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import asyncpg
import jwt

from app.core.errors import ApiError
from app.keys import SigningKey


def issue_access_token(
    key: SigningKey,
    user_id: uuid.UUID,
    role: str,
    *,
    issuer: str,
    audience: str,
    ttl_seconds: int,
    now: datetime | None = None,
) -> str:
    now = now or datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iss": issuer,
        "aud": audience,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, key.private_key, algorithm="RS256", headers={"kid": key.kid})


# ── refresh-токени ───────────────────────────────────────────────────────────
#
# Випадковий рядок 256 біт у cookie HttpOnly; у базі — лише SHA-256 від
# нього. Кожне оновлення видає новий токен і відкликає старий (rotated).
# Якщо ротований токен приходить знову пізніше ніж за REFRESH_RACE_SECONDS,
# його хтось скопіював: відкликаються всі токени користувача. Повтор у
# межах вікна — це дві вкладки, що оновлюють сесію одночасно: відповідь
# refresh_race без відкликання. Токени, відкликані з інших причин (вихід,
# диспетчер), просто недійсні.

REFRESH_RACE_SECONDS = 30


class RefreshReused(Exception):
    def __init__(self, user_id: uuid.UUID):
        super().__init__(str(user_id))
        self.user_id = user_id


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_refresh_token() -> tuple[str, str]:
    """Новий refresh-токен і його хеш для бази."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


async def store_refresh(conn: asyncpg.Connection, user_id: uuid.UUID, token_hash: str, ttl_days: int) -> None:
    # Прострочені рядки нічого не дають (такий токен недійсний за будь-яких
    # умов) — прибираємо їх тут же, щоб таблиця не росла. Відкликані, але
    # не прострочені лишаються: за ними розпізнається крадіжка.
    await conn.execute("DELETE FROM refresh_token WHERE expires_at < now()")
    await conn.execute(
        "INSERT INTO refresh_token (user_id, token_hash, expires_at) VALUES ($1, $2, now() + make_interval(days => $3))",
        user_id,
        token_hash,
        ttl_days,
    )


async def rotate_refresh(conn: asyncpg.Connection, presented: str) -> uuid.UUID:
    """Відкликає пред'явлений токен і повертає власника.

    Невідомий чи прострочений — 401 invalid_refresh. Уже відкликаний —
    RefreshReused: викликач відкликає всі токени користувача окремою
    транзакцією (ця буде відкочена разом із помилкою).
    """
    row = await conn.fetchrow(
        """SELECT id, user_id, revoked_at, revoke_reason,
                  expires_at <= now() AS expired,
                  revoked_at > now() - make_interval(secs => $2) AS recent
             FROM refresh_token WHERE token_hash = $1 FOR UPDATE""",
        hash_token(presented),
        REFRESH_RACE_SECONDS,
    )
    if row is None or row["expired"]:
        raise ApiError(401, "invalid_refresh", "Сесія недійсна, увійдіть знову")
    if row["revoked_at"] is not None:
        if row["revoke_reason"] != "rotated":
            raise ApiError(401, "invalid_refresh", "Сесія недійсна, увійдіть знову")
        if row["recent"]:
            raise ApiError(401, "refresh_race", "Сесію щойно оновлено в іншій вкладці")
        raise RefreshReused(row["user_id"])
    await conn.execute(
        "UPDATE refresh_token SET revoked_at = now(), revoke_reason = 'rotated' WHERE id = $1", row["id"]
    )
    return row["user_id"]


async def revoke_all(conn: asyncpg.Connection, user_id: uuid.UUID, reason: str) -> None:
    await conn.execute(
        "UPDATE refresh_token SET revoked_at = now(), revoke_reason = $2 WHERE user_id = $1 AND revoked_at IS NULL",
        user_id,
        reason,
    )


async def revoke_presented(conn: asyncpg.Connection, presented: str) -> None:
    await conn.execute(
        "UPDATE refresh_token SET revoked_at = now(), revoke_reason = 'logout' "
        "WHERE token_hash = $1 AND revoked_at IS NULL",
        hash_token(presented),
    )
