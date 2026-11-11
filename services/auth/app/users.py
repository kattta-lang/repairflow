"""Користувачі Auth.

Клієнт — будь-хто з Google-акаунтом: перший вхід створює запис з роллю
client. Майстер і диспетчер — лише за запрошенням диспетчера: запис з
email і роллю створюється заздалегідь, а перший вхід через Google з цим
email прив'язує до нього Google-акаунт.
"""

import uuid
from dataclasses import asdict, dataclass

import asyncpg

from app.core.errors import ApiError
from app.google import GoogleIdentity

_COLUMNS = "id, email, google_sub, full_name, phone, role, active"


@dataclass(frozen=True)
class User:
    id: uuid.UUID
    email: str
    full_name: str | None
    phone: str | None
    role: str
    active: bool

    @classmethod
    def from_row(cls, row) -> "User":
        return cls(
            id=row["id"],
            email=row["email"],
            full_name=row["full_name"],
            phone=row["phone"],
            role=row["role"],
            active=row["active"],
        )

    def public(self) -> dict:
        """Профіль для самого користувача (/me, вхід)."""
        data = self.admin()
        data.pop("active")
        return data

    def admin(self) -> dict:
        """Запис для диспетчера: разом з ознакою активності."""
        data = asdict(self)
        data["id"] = str(self.id)
        return data


def _inactive() -> ApiError:
    return ApiError(403, "user_inactive", "Обліковий запис вимкнено")


async def login_google(conn: asyncpg.Connection, identity: GoogleIdentity, *, retry: bool = True) -> User:
    row = await conn.fetchrow(f"SELECT {_COLUMNS} FROM app_user WHERE google_sub = $1", identity.sub)
    if row is None:
        row = await conn.fetchrow(f"SELECT {_COLUMNS} FROM app_user WHERE email = $1 FOR UPDATE", identity.email)
        if row is not None:
            # Той самий google_sub — паралельний вхід цієї ж людини щойно прив'язав акаунт.
            if row["google_sub"] not in (None, identity.sub):
                raise ApiError(409, "account_conflict", "Цей email уже прив'язано до іншого Google-акаунта")
            if not row["active"]:
                raise _inactive()
        if row is not None and row["google_sub"] is None:
            row = await conn.fetchrow(
                f"""UPDATE app_user
                       SET google_sub = $2, full_name = coalesce(full_name, $3), updated_at = now()
                     WHERE id = $1
                 RETURNING {_COLUMNS}""",
                row["id"],
                identity.sub,
                identity.name,
            )
        elif row is None:
            row = await conn.fetchrow(
                f"""INSERT INTO app_user (email, google_sub, full_name, role)
                    VALUES ($1, $2, $3, 'client')
                    ON CONFLICT DO NOTHING
                 RETURNING {_COLUMNS}""",
                identity.email,
                identity.sub,
                identity.name,
            )
            if row is None and retry:
                # Паралельний перший вхід (подвійне натискання) уже створив запис.
                return await login_google(conn, identity, retry=False)
            if row is None:
                raise ApiError(409, "account_conflict", "Цей email уже прив'язано до іншого Google-акаунта")
    user = User.from_row(row)
    if not user.active:
        raise _inactive()
    return user


async def get_user(conn: asyncpg.Connection, user_id: uuid.UUID) -> User | None:
    row = await conn.fetchrow(f"SELECT {_COLUMNS} FROM app_user WHERE id = $1", user_id)
    return User.from_row(row) if row else None


# ── керування користувачами (диспетчер) ──────────────────────────────────────


async def create_invite(
    conn: asyncpg.Connection, email: str, role: str, full_name: str | None, phone: str | None
) -> User:
    """Запрошення: запис з email і роллю, Google-акаунт прив'яжеться при першому вході."""
    try:
        row = await conn.fetchrow(
            f"""INSERT INTO app_user (email, role, full_name, phone)
                VALUES ($1, $2, $3, $4)
             RETURNING {_COLUMNS}""",
            email.strip().lower(),
            role,
            full_name,
            phone,
        )
    except asyncpg.UniqueViolationError:
        raise ApiError(409, "email_taken", "Користувач з таким email уже існує")
    return User.from_row(row)


async def list_users(conn: asyncpg.Connection, role: str | None = None) -> list[User]:
    rows = await conn.fetch(
        f"SELECT {_COLUMNS} FROM app_user WHERE $1::text IS NULL OR role = $1 ORDER BY created_at, email", role
    )
    return [User.from_row(r) for r in rows]


ROLE_CHANGE_LOCK = 7382002


async def update_user(conn: asyncpg.Connection, user_id: uuid.UUID, changes: dict) -> User:
    """Змінює роль, активність чи контакти.

    Зміна ролі чи вимкнення відкликає refresh-токени: користувач увійде
    знову вже з новою роллю. Останнього активного диспетчера не можна ні
    понизити, ні вимкнути — інакше керувати системою стане нікому.
    """
    if "role" in changes or "active" in changes:
        # Зміни ролей і активності — по черзі: інакше два диспетчери, що
        # одночасно понижують один одного, обидва пройшли б перевірку нижче.
        await conn.execute("SELECT pg_advisory_xact_lock($1)", ROLE_CHANGE_LOCK)
    row = await conn.fetchrow(f"SELECT {_COLUMNS} FROM app_user WHERE id = $1 FOR UPDATE", user_id)
    if row is None:
        raise ApiError(404, "not_found", "Користувача не знайдено")
    current = User.from_row(row)
    new_role = changes.get("role", current.role)
    new_active = changes.get("active", current.active)
    loses_dispatcher = current.role == "dispatcher" and current.active and (new_role != "dispatcher" or not new_active)
    if loses_dispatcher:
        others = await conn.fetchval(
            "SELECT count(*) FROM app_user WHERE role = 'dispatcher' AND active AND id <> $1", user_id
        )
        if others == 0:
            raise ApiError(409, "last_dispatcher", "Це останній активний диспетчер")
    row = await conn.fetchrow(
        f"""UPDATE app_user
               SET role = $2, active = $3,
                   full_name = coalesce($4, full_name), phone = coalesce($5, phone),
                   updated_at = now()
             WHERE id = $1
         RETURNING {_COLUMNS}""",
        user_id,
        new_role,
        new_active,
        changes.get("full_name"),
        changes.get("phone"),
    )
    if new_role != current.role or not new_active:
        await conn.execute(
            """UPDATE refresh_token SET revoked_at = now(), revoke_reason = 'admin'
                WHERE user_id = $1 AND revoked_at IS NULL""",
            user_id,
        )
    return User.from_row(row)


async def ensure_bootstrap_dispatcher(pool: asyncpg.Pool, email: str | None) -> None:
    """Перший диспетчер з .env, якщо активних диспетчерів ще немає.

    Якщо такий email уже є (людина встигла увійти клієнтом) — запис
    отримує роль диспетчера.
    """
    if not email:
        return
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(7382003)")
            exists = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM app_user WHERE role = 'dispatcher' AND active)")
            if exists:
                return
            await conn.execute(
                """INSERT INTO app_user (email, role) VALUES ($1, 'dispatcher')
                   ON CONFLICT (email) DO UPDATE SET role = 'dispatcher', active = true, updated_at = now()""",
                email.strip().lower(),
            )


async def get_user_by_email(conn: asyncpg.Connection, email: str) -> User | None:
    row = await conn.fetchrow(f"SELECT {_COLUMNS} FROM app_user WHERE email = $1", email.strip().lower())
    return User.from_row(row) if row else None
