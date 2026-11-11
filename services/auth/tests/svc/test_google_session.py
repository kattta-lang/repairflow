"""Вхід через Google, оновлення й відкликання сесії."""

import asyncio
import hashlib
import time
import uuid
from http.cookies import SimpleCookie

import pytest

from app.core.db import transaction
from app.core.errors import ApiError
from app.core.security import KeysUnavailable
from app.google import GoogleIdentity, GoogleVerifier
from app.tokens import hash_token
from app.users import login_google


def refresh_cookie(response):
    cookie = SimpleCookie()
    for header in response.headers.get_list("set-cookie"):
        cookie.load(header)
    return cookie["rf_refresh"]


def with_cookie(value):
    return {"Cookie": f"rf_refresh={value}"}


async def google_login(client, token):
    return await client.post("/google", json={"credential": token})


async def test_google_login_creates_client_and_sets_cookie(auth_app, google_token):
    app, client = auth_app
    r = await google_login(client, google_token(email="New.Client@Example.com"))
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == 900
    assert body["user"]["role"] == "client"
    assert body["user"]["email"] == "new.client@example.com"
    morsel = refresh_cookie(r)
    assert morsel["httponly"] and morsel["secure"]
    assert morsel["samesite"].lower() == "strict"
    assert morsel["path"] == "/api/auth"
    stored = await app.state.pool.fetchval("SELECT token_hash FROM refresh_token")
    assert stored == hashlib.sha256(morsel.value.encode()).hexdigest()


async def test_google_login_links_invite_by_email(auth_app, google_token):
    app, client = auth_app
    await app.state.pool.execute("INSERT INTO app_user (email, role) VALUES ('master@example.com', 'master')")
    r = await google_login(client, google_token(email="master@example.com", sub="google-sub-1"))
    assert r.json()["user"]["role"] == "master"
    assert await app.state.pool.fetchval("SELECT google_sub FROM app_user") == "google-sub-1"
    # Повторний вхід знаходить користувача за google_sub.
    r = await google_login(client, google_token(email="master@example.com", sub="google-sub-1"))
    assert r.json()["user"]["role"] == "master"
    assert await app.state.pool.fetchval("SELECT count(*) FROM app_user") == 1


async def test_inactive_invite_is_403_and_creates_nothing(auth_app, google_token):
    app, client = auth_app
    await app.state.pool.execute(
        "INSERT INTO app_user (email, role, active) VALUES ('gone@example.com', 'master', false)"
    )
    r = await google_login(client, google_token(email="gone@example.com"))
    assert (r.status_code, r.json()["error"]) == (403, "user_inactive")
    assert await app.state.pool.fetchval("SELECT count(*) FROM app_user") == 1
    assert await app.state.pool.fetchval("SELECT count(*) FROM refresh_token") == 0


async def test_email_linked_to_other_google_account_is_409(auth_app, google_token):
    app, client = auth_app
    await google_login(client, google_token(email="owner@example.com", sub="first"))
    r = await google_login(client, google_token(email="owner@example.com", sub="second"))
    assert (r.status_code, r.json()["error"]) == (409, "account_conflict")


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": int(time.time()) - 120},
        {"aud": "someone-else.apps.googleusercontent.com"},
        {"iss": "https://evil.example.com"},
        {"email_verified": False},
        {"iat": int(time.time()) + 600},
        {"nbf": int(time.time()) + 600},
    ],
    ids=["expired", "wrong-audience", "wrong-issuer", "unverified-email", "future-iat", "future-nbf"],
)
async def test_bad_google_tokens_are_401(auth_app, google_token, claims):
    _, client = auth_app
    r = await google_login(client, google_token(**claims))
    assert (r.status_code, r.json()["error"]) == (401, "invalid_google_token")


async def test_garbage_credential_is_401(auth_app):
    _, client = auth_app
    r = await google_login(client, "x")
    assert (r.status_code, r.json()["error"]) == (401, "invalid_google_token")


async def test_google_not_configured_is_503(google_key_source, google_token):
    with pytest.raises(ApiError) as err:
        await GoogleVerifier("", google_key_source).verify(google_token())
    assert (err.value.status, err.value.code) == (503, "google_not_configured")


async def test_google_keys_unreachable_is_503(google_token):
    # Google недоступний — це не «ваш вхід недійсний».
    async def down(kid):
        raise KeysUnavailable("https://www.googleapis.com/oauth2/v3/certs")

    with pytest.raises(ApiError) as err:
        await GoogleVerifier("test-client.apps.googleusercontent.com", down).verify(google_token())
    assert (err.value.status, err.value.code) == (503, "google_unavailable")


async def login_in_own_tx(pool, identity):
    async with transaction(pool) as conn:
        return await login_google(conn, identity)


async def test_concurrent_first_login_creates_one_client(migrated_pool):
    # Подвійне натискання кнопки Google: два перші входи одночасно.
    identity = GoogleIdentity(sub="g-new", email="new@example.com", email_verified=True, name=None)
    async with migrated_pool.acquire() as conn:
        tx = conn.transaction()
        await tx.start()
        first = await login_google(conn, identity)
        second = asyncio.create_task(login_in_own_tx(migrated_pool, identity))
        await asyncio.sleep(0.3)
        await tx.commit()
    assert (await second).id == first.id
    assert await migrated_pool.fetchval("SELECT count(*) FROM app_user") == 1


async def test_concurrent_invite_login_by_the_same_person(migrated_pool):
    await migrated_pool.execute("INSERT INTO app_user (email, role) VALUES ('m@example.com', 'master')")
    identity = GoogleIdentity(sub="g-m", email="m@example.com", email_verified=True, name=None)
    async with migrated_pool.acquire() as conn:
        tx = conn.transaction()
        await tx.start()
        first = await login_google(conn, identity)
        second = asyncio.create_task(login_in_own_tx(migrated_pool, identity))
        await asyncio.sleep(0.3)
        await tx.commit()
    user = await second
    assert (user.id, user.role) == (first.id, "master")


async def test_sessions_purge_expired_refresh_tokens(auth_app, google_token):
    app, client = auth_app
    stale = refresh_cookie(await google_login(client, google_token(sub="old", email="old@example.com"))).value
    await app.state.pool.execute("UPDATE refresh_token SET expires_at = now() - interval '1 minute'")
    rotated = refresh_cookie(await google_login(client, google_token(sub="cur", email="cur@example.com"))).value
    current = refresh_cookie(await client.post("/refresh", headers=with_cookie(rotated))).value
    hashes = {r["token_hash"] for r in await app.state.pool.fetch("SELECT token_hash FROM refresh_token")}
    assert hash_token(stale) not in hashes
    # Ротований, але не прострочений лишається: за ним розпізнається крадіжка.
    assert {hash_token(rotated), hash_token(current)} <= hashes


async def test_refresh_rotates_cookie(auth_app, google_token):
    app, client = auth_app
    first = refresh_cookie(await google_login(client, google_token())).value
    r = await client.post("/refresh", headers=with_cookie(first))
    assert r.status_code == 200
    assert r.json()["access_token"]
    second = refresh_cookie(r).value
    assert second != first
    old_hash = hashlib.sha256(first.encode()).hexdigest()
    assert await app.state.pool.fetchval(
        "SELECT revoked_at IS NOT NULL FROM refresh_token WHERE token_hash = $1", old_hash
    ) is True


async def test_refresh_reuse_revokes_all(auth_app, google_token):
    app, client = auth_app
    first = refresh_cookie(await google_login(client, google_token())).value
    second = refresh_cookie(await client.post("/refresh", headers=with_cookie(first))).value
    # Повтор поза вікном гонки: токен ротовано хвилину тому — це крадіжка.
    await app.state.pool.execute("UPDATE refresh_token SET revoked_at = now() - interval '1 minute' WHERE revoked_at IS NOT NULL")
    r = await client.post("/refresh", headers=with_cookie(first))
    assert (r.status_code, r.json()["error"]) == (401, "refresh_reused")
    r = await client.post("/refresh", headers=with_cookie(second))
    assert r.status_code == 401
    assert await app.state.pool.fetchval("SELECT count(*) FROM refresh_token WHERE revoked_at IS NULL") == 0


async def test_parallel_refresh_within_grace_is_race_not_theft(auth_app, google_token):
    # Дві вкладки оновлюють сесію з тією самою cookie майже одночасно.
    app, client = auth_app
    first = refresh_cookie(await google_login(client, google_token())).value
    second = refresh_cookie(await client.post("/refresh", headers=with_cookie(first))).value
    r = await client.post("/refresh", headers=with_cookie(first))
    assert (r.status_code, r.json()["error"]) == (401, "refresh_race")
    assert "rf_refresh" not in r.headers.get("set-cookie", "")
    assert (await client.post("/refresh", headers=with_cookie(second))).status_code == 200


async def test_admin_revocation_is_not_treated_as_theft(auth_app, google_token):
    # Майстер на телефоні й ноутбуці; диспетчер змінив йому роль.
    from app.core.db import transaction
    from app.users import update_user

    app, client = auth_app
    login = await google_login(client, google_token(sub="two-devices"))
    phone = refresh_cookie(login).value
    laptop = refresh_cookie(await google_login(client, google_token(sub="two-devices"))).value
    async with transaction(app.state.pool) as conn:
        await update_user(conn, uuid.UUID(login.json()["user"]["id"]), {"role": "master"})
    relogin = refresh_cookie(await google_login(client, google_token(sub="two-devices"))).value
    for stale in (phone, laptop):
        r = await client.post("/refresh", headers=with_cookie(stale))
        assert (r.status_code, r.json()["error"]) == (401, "invalid_refresh")
    r = await client.post("/refresh", headers=with_cookie(relogin))
    assert r.status_code == 200
    assert r.json()["user"]["role"] == "master"


async def test_failed_refresh_clears_cookie(auth_app):
    _, client = auth_app
    r = await client.post("/refresh", headers=with_cookie("not-a-token"))
    assert (r.status_code, r.json()["error"]) == (401, "invalid_refresh")
    assert refresh_cookie(r).value == ""


async def test_refresh_without_cookie_is_401(auth_app):
    _, client = auth_app
    r = await client.post("/refresh")
    assert (r.status_code, r.json()["error"]) == (401, "invalid_refresh")


async def test_logout_revokes_and_clears_cookie(auth_app, google_token):
    app, client = auth_app
    value = refresh_cookie(await google_login(client, google_token())).value
    r = await client.post("/logout", headers=with_cookie(value))
    assert r.status_code == 204
    assert refresh_cookie(r).value == ""
    assert await app.state.pool.fetchval("SELECT revoked_at IS NOT NULL FROM refresh_token") is True
    assert (await client.post("/refresh", headers=with_cookie(value))).status_code == 401


async def test_me_returns_current_user(auth_app, google_token):
    _, client = auth_app
    login = (await google_login(client, google_token(email="me@example.com"))).json()
    r = await client.get("/me", headers={"Authorization": f"Bearer {login['access_token']}"})
    assert r.status_code == 200
    assert r.json() == login["user"]
    assert (await client.get("/me")).status_code == 401


async def test_config_exposes_client_id(auth_app):
    _, client = auth_app
    assert (await client.get("/config")).json() == {"google_client_id": "test-client.apps.googleusercontent.com"}
