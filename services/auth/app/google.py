"""Перевірка ID-токена Google.

Google лише підтверджує, хто користувач. Ролі й токени, з якими працюють
сервіси, — наші; токен Google далі ніде не використовується.
"""

from dataclasses import dataclass

import jwt

from app.core.errors import ApiError
from app.core.security import KeySource, KeysUnavailable

GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = frozenset({"accounts.google.com", "https://accounts.google.com"})
# Допустима розбіжність годинників із Google, секунд.
LEEWAY_SECONDS = 30


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    email_verified: bool
    name: str | None


def _invalid() -> ApiError:
    return ApiError(401, "invalid_google_token", "Не вдалося підтвердити вхід через Google")


class GoogleVerifier:
    def __init__(self, client_id: str, key_source: KeySource):
        self.client_id = client_id
        self.key_source = key_source

    async def verify(self, id_token: str) -> GoogleIdentity:
        if not self.client_id:
            raise ApiError(503, "google_not_configured", "Вхід через Google не налаштовано: немає GOOGLE_CLIENT_ID")
        try:
            kid = jwt.get_unverified_header(id_token).get("kid")
        except jwt.PyJWTError:
            raise _invalid()
        try:
            key = await self.key_source(kid) if kid else None
        except KeysUnavailable:
            raise ApiError(503, "google_unavailable", "Google тимчасово недоступний, спробуйте за хвилину")
        if key is None:
            raise _invalid()
        try:
            claims = jwt.decode(
                id_token,
                key,
                algorithms=["RS256"],
                audience=self.client_id,
                leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError:
            raise _invalid()
        verified = claims.get("email_verified") in (True, "true")
        email = (claims.get("email") or "").strip().lower()
        if claims["iss"] not in GOOGLE_ISSUERS or not verified or not email:
            raise _invalid()
        return GoogleIdentity(sub=claims["sub"], email=email, email_verified=True, name=claims.get("name"))
