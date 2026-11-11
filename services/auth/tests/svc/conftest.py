"""Фікстури тестів сервісу Auth (власні, не з шаблону)."""

import time
import uuid

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core.config import load_settings
from app.main import create_app
from app.settings import AuthSettings

CLIENT_ID = "test-client.apps.googleusercontent.com"
GOOGLE_KID = "google-test-key"


@pytest.fixture
def auth_settings():
    return AuthSettings(
        google_client_id=CLIENT_ID,
        access_ttl=900,
        refresh_ttl_days=14,
        cookie_secure=True,
        cookie_path="/api/auth",
        bootstrap_dispatcher_email=None,
        dev_login_enabled=False,
    )


@pytest.fixture(scope="session")
def google_key():
    """Ключ, яким у тестах «підписує» Google."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def google_key_source(google_key):
    async def source(kid):
        return google_key.public_key() if kid == GOOGLE_KID else None

    return source


@pytest.fixture(scope="session")
def google_token(google_key):
    """ID-токен, як його видає Google Identity Services."""

    def factory(email="client@example.com", sub=None, **claims):
        now = int(time.time())
        payload = {
            "iss": "https://accounts.google.com",
            "aud": CLIENT_ID,
            "sub": sub or uuid.uuid4().hex,
            "email": email,
            "email_verified": True,
            "name": "Тестовий Користувач",
            "iat": now,
            "exp": now + 3600,
        }
        payload.update(claims)
        return jwt.encode(payload, google_key, algorithm="RS256", headers={"kid": GOOGLE_KID})

    return factory


@pytest.fixture
async def auth_app(db_url, auth_settings, google_key_source):
    """Запущений Auth на тимчасовій базі; повертає (app, client)."""
    settings = load_settings({"SERVICE_NAME": "auth", "DATABASE_URL": db_url, "RABBITMQ_URL": ""})
    app = create_app(settings=settings, auth_settings=auth_settings, google_key_source=google_key_source)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
            yield app, client
