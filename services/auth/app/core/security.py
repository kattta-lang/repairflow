# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Перевірка токенів Auth і ролей.

Auth підписує access-токени ключем RS256; публічні ключі віддає за JWKS.
Кожен сервіс перевіряє токен сам, без запиту до Auth на кожну дію:
підпис, iss, aud, exp і роль. Право на конкретний об'єкт («наряд мій?»)
перевіряє вже код сервісу — тут лише «хто це і з якою роллю».

    @router.get("/queue")
    async def queue(user: Principal = Depends(require_role("dispatcher"))): ...
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx
import jwt
from fastapi import Depends, Request
from jwt.algorithms import RSAAlgorithm

from .errors import ApiError

log = logging.getLogger(__name__)

ROLES = ("client", "master", "dispatcher")

# kid → публічний ключ або None, якщо ключ невідомий. Якщо джерело ключів
# недоступне — KeysUnavailable.
KeySource = Callable[[str], Awaitable[Any | None]]


class KeysUnavailable(Exception):
    """Не вдалося отримати публічні ключі: джерело недоступне."""


@dataclass(frozen=True)
class Principal:
    id: UUID
    role: str


def _unauthorized() -> ApiError:
    return ApiError(401, "unauthorized", "Недійсний або прострочений токен")


class JwksKeySource:
    """Публічні ключі з JWKS за URL, з кешем.

    Невідомий kid спричиняє повторне завантаження JWKS — так сервіс бачить
    новий ключ після ротації в Auth. Але не частіше ніж раз на
    min_refresh_seconds: потік токенів з вигаданим kid не завалить Auth.
    """

    def __init__(self, url: str, client: httpx.AsyncClient | None = None, min_refresh_seconds: float = 30.0):
        self.url = url
        self.min_refresh_seconds = min_refresh_seconds
        self._client = client
        self._keys: dict[str, Any] = {}
        self._last_fetch: float | None = None
        self._fetch_failed = False
        self._lock = asyncio.Lock()

    async def __call__(self, kid: str) -> Any | None:
        if kid in self._keys:
            return self._keys[kid]
        async with self._lock:
            if kid in self._keys:
                return self._keys[kid]
            now = time.monotonic()
            if self._last_fetch is not None and now - self._last_fetch < self.min_refresh_seconds:
                if self._fetch_failed:
                    raise KeysUnavailable(self.url)
                return None
            self._last_fetch = now
            try:
                document = await self._fetch()
            except (httpx.HTTPError, ValueError) as exc:
                self._fetch_failed = True
                log.warning("не вдалося завантажити JWKS з %s", self.url)
                raise KeysUnavailable(self.url) from exc
            self._fetch_failed = False
            self._keys = {
                jwk["kid"]: RSAAlgorithm.from_jwk(jwk)
                for jwk in document.get("keys", [])
                if jwk.get("kty") == "RSA" and "kid" in jwk
            }
            return self._keys.get(kid)

    async def _fetch(self) -> dict:
        if self._client is not None:
            response = await self._client.get(self.url)
        else:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(self.url)
        response.raise_for_status()
        return response.json()


class TokenVerifier:
    def __init__(self, key_source: KeySource, issuer: str, audience: str):
        self.key_source = key_source
        self.issuer = issuer
        self.audience = audience

    async def verify(self, token: str) -> Principal:
        try:
            kid = jwt.get_unverified_header(token).get("kid")
        except jwt.PyJWTError:
            raise _unauthorized()
        try:
            key = await self.key_source(kid) if kid else None
        except KeysUnavailable:
            # Не «токен поганий»: 401 змусив би клієнта входити заново.
            raise ApiError(503, "auth_unavailable", "Сервіс автентифікації тимчасово недоступний")
        if key is None:
            raise _unauthorized()
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.audience,
                issuer=self.issuer,
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            )
            user_id = UUID(claims["sub"])
        except (jwt.PyJWTError, ValueError):
            raise _unauthorized()
        if claims.get("role") not in ROLES:
            raise _unauthorized()
        return Principal(id=user_id, role=claims["role"])


async def current_principal(request: Request) -> Principal:
    """Залежність FastAPI: автентифікований користувач або 401."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ApiError(401, "unauthorized", "Потрібна автентифікація")
    return await request.app.state.verifier.verify(token)


def require_role(*roles: str) -> Callable[..., Awaitable[Principal]]:
    """Залежність FastAPI: користувач з однією з ролей, інакше 403."""
    unknown = set(roles) - set(ROLES)
    if unknown:
        raise ValueError(f"невідомі ролі: {sorted(unknown)}")

    async def dependency(principal: Principal = Depends(current_principal)) -> Principal:
        if principal.role not in roles:
            raise ApiError(403, "forbidden", "Недостатньо прав")
        return principal

    return dependency
