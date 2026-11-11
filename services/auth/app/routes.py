"""HTTP API сервісу Auth (docs/common-code.md, розділ 2).

Шлюз віддає ці маршрути під /api/auth/…; cookie refresh-токена має
Path=/api/auth, тож браузер надсилає його лише сюди.
"""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.db import transaction
from app.core.errors import ApiError, error_response
from app.core.security import Principal, current_principal, require_role
from app.keys import jwks
from app.tokens import (
    RefreshReused,
    issue_access_token,
    new_refresh_token,
    revoke_all,
    revoke_presented,
    rotate_refresh,
    store_refresh,
)
from app.users import (
    User,
    create_invite,
    get_user,
    get_user_by_email,
    list_users,
    login_google,
    update_user,
)

router = APIRouter()

REFRESH_COOKIE = "rf_refresh"


class GoogleLogin(BaseModel):
    credential: str


async def issue_session(request: Request, conn, user: User) -> Response:
    """Access-токен у тілі відповіді, новий refresh-токен — у cookie."""
    auth = request.app.state.auth_settings
    core = request.app.state.settings
    access = issue_access_token(
        request.app.state.signing_key,
        user.id,
        user.role,
        issuer=core.jwt_issuer,
        audience=core.jwt_audience,
        ttl_seconds=auth.access_ttl,
    )
    token, token_hash = new_refresh_token()
    await store_refresh(conn, user.id, token_hash, auth.refresh_ttl_days)
    response = JSONResponse(
        {"access_token": access, "token_type": "Bearer", "expires_in": auth.access_ttl, "user": user.public()}
    )
    response.set_cookie(
        REFRESH_COOKIE,
        token,
        max_age=auth.refresh_ttl_days * 86400,
        path=auth.cookie_path,
        secure=auth.cookie_secure,
        httponly=True,
        samesite="strict",
    )
    return response


@router.post("/google")
async def google_login(body: GoogleLogin, request: Request):
    """ID-токен Google → наша сесія."""
    identity = await request.app.state.google_verifier.verify(body.credential)
    async with transaction(request.app.state.pool) as conn:
        user = await login_google(conn, identity)
        return await issue_session(request, conn, user)


def clear_refresh_cookie(request: Request, response: Response) -> Response:
    auth = request.app.state.auth_settings
    response.delete_cookie(
        REFRESH_COOKIE, path=auth.cookie_path, secure=auth.cookie_secure, httponly=True, samesite="strict"
    )
    return response


def session_error(request: Request, status: int, code: str, message: str) -> Response:
    """Помилка сесії: недійсну cookie прибираємо, щоб браузер не пред'являв її знову."""
    return clear_refresh_cookie(request, error_response(status, code, message))


@router.post("/refresh")
async def refresh(request: Request):
    """Нова пара токенів за refresh-cookie; старий токен відкликається."""
    presented = request.cookies.get(REFRESH_COOKIE)
    if not presented:
        return session_error(request, 401, "invalid_refresh", "Сесія недійсна, увійдіть знову")
    pool = request.app.state.pool
    try:
        async with transaction(pool) as conn:
            user_id = await rotate_refresh(conn, presented)
            user = await get_user(conn, user_id)
            if user is not None and user.active:
                return await issue_session(request, conn, user)
            await revoke_all(conn, user_id, "admin")
        return session_error(request, 403, "user_inactive", "Обліковий запис вимкнено")
    except RefreshReused as reused:
        async with transaction(pool) as conn:
            await revoke_all(conn, reused.user_id, "reuse")
        return session_error(request, 401, "refresh_reused", "Сесію відкликано з міркувань безпеки, увійдіть знову")
    except ApiError as exc:
        if exc.code == "refresh_race":
            # Cookie не чіпаємо: інша вкладка вже могла отримати нову.
            raise
        return session_error(request, exc.status, exc.code, exc.message)


@router.post("/logout", status_code=204)
async def logout(request: Request):
    """Відкликати refresh-токен цього браузера. Access-токен не потрібен."""
    presented = request.cookies.get(REFRESH_COOKIE)
    if presented:
        async with transaction(request.app.state.pool) as conn:
            await revoke_presented(conn, presented)
    return clear_refresh_cookie(request, Response(status_code=204))


@router.get("/me")
async def me(request: Request, principal: Principal = Depends(current_principal)):
    async with request.app.state.pool.acquire() as conn:
        user = await get_user(conn, principal.id)
    if user is None:
        raise ApiError(404, "not_found", "Користувача не знайдено")
    return user.public()


@router.get("/config")
async def config(request: Request):
    """Публічні налаштування для сторінки входу."""
    return {"google_client_id": request.app.state.auth_settings.google_client_id}


@router.get("/.well-known/jwks.json")
async def jwks_document(request: Request):
    """Публічні ключі для перевірки наших токенів."""
    return await jwks(request.app.state.pool)


# ── керування користувачами (лише диспетчер) ─────────────────────────────────


# Достатня перевірка формату: точну адресу підтвердить вхід через Google.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class Invite(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=254)
    role: Literal["client", "master", "dispatcher"]
    full_name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)


class UserPatch(BaseModel):
    role: Literal["client", "master", "dispatcher"] | None = None
    active: bool | None = None
    full_name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)


@router.post("/users", status_code=201)
async def invite_user(body: Invite, request: Request, _: Principal = Depends(require_role("dispatcher"))):
    """Запросити майстра чи диспетчера за email."""
    async with transaction(request.app.state.pool) as conn:
        user = await create_invite(conn, body.email, body.role, body.full_name, body.phone)
    return user.admin()


@router.get("/users")
async def users(
    request: Request,
    role: Literal["client", "master", "dispatcher"] | None = None,
    _: Principal = Depends(require_role("dispatcher")),
):
    async with request.app.state.pool.acquire() as conn:
        return [u.admin() for u in await list_users(conn, role)]


@router.patch("/users/{user_id}")
async def patch_user(
    user_id: uuid.UUID, body: UserPatch, request: Request, _: Principal = Depends(require_role("dispatcher"))
):
    async with transaction(request.app.state.pool) as conn:
        user = await update_user(conn, user_id, body.model_dump(exclude_unset=True, exclude_none=True))
    return user.admin()


# ── вхід для тестів ──────────────────────────────────────────────────────────
# Підключається лише з AUTH_DEV_LOGIN_ENABLED=true; шлюз /dev/ назовні не
# пропускає ніколи — тести й seed звертаються до auth:8000 зсередини мережі.

dev_router = APIRouter()


class DevLogin(BaseModel):
    email: str


@dev_router.post("/dev/login", include_in_schema=False)
async def dev_login(body: DevLogin, request: Request):
    async with transaction(request.app.state.pool) as conn:
        user = await get_user_by_email(conn, body.email)
        if user is None:
            raise ApiError(404, "not_found", "Користувача не знайдено")
        if not user.active:
            raise ApiError(403, "user_inactive", "Обліковий запис вимкнено")
        return await issue_session(request, conn, user)


TEST_EMAIL_DOMAIN = "@example.com"


@dev_router.post("/dev/delete-user", include_in_schema=False, status_code=204)
async def dev_delete_user(body: DevLogin, request: Request):
    """Прибирання після наскрізних тестів: лише адреси зарезервованого домену example.com."""
    email = body.email.strip().lower()
    if not email.endswith(TEST_EMAIL_DOMAIN):
        raise ApiError(403, "not_test_address", "Видаляти можна лише тестові адреси @example.com")
    async with transaction(request.app.state.pool) as conn:
        deleted = await conn.fetchval("DELETE FROM app_user WHERE email = $1 RETURNING id", email)
    if deleted is None:
        raise ApiError(404, "not_found", "Користувача не знайдено")
    return Response(status_code=204)
