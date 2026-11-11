"""Запрошення й керування користувачами, перший диспетчер, вхід для тестів."""

import asyncio
import dataclasses

import httpx
import pytest

from app.core.config import load_settings
from app.core.db import transaction
from app.core.errors import ApiError
from app.main import create_app
from app.tokens import issue_access_token
from app.users import ensure_bootstrap_dispatcher, update_user


async def add_user(pool, email, role, active=True):
    return await pool.fetchval(
        "INSERT INTO app_user (email, role, active) VALUES ($1, $2, $3) RETURNING id", email, role, active
    )


def bearer(app, user_id, role):
    token = issue_access_token(
        app.state.signing_key, user_id, role, issuer="repairflow-auth", audience="repairflow", ttl_seconds=900
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def admin(auth_app):
    app, client = auth_app
    dispatcher = await add_user(app.state.pool, "boss@example.com", "dispatcher")
    return app, client, dispatcher, bearer(app, dispatcher, "dispatcher")


async def test_dispatcher_invites_master(admin):
    app, client, _, headers = admin
    r = await client.post(
        "/users",
        json={"email": "Master@Example.com", "role": "master", "full_name": "Петро", "phone": "+380501112233"},
        headers=headers,
    )
    assert r.status_code == 201
    body = r.json()
    assert (body["email"], body["role"], body["active"]) == ("master@example.com", "master", True)
    assert await app.state.pool.fetchval("SELECT google_sub FROM app_user WHERE email = 'master@example.com'") is None


async def test_non_dispatcher_cannot_invite(admin):
    app, client, _, _ = admin
    master = await add_user(app.state.pool, "m@example.com", "master")
    r = await client.post("/users", json={"email": "x@example.com", "role": "master"}, headers=bearer(app, master, "master"))
    assert (r.status_code, r.json()["error"]) == (403, "forbidden")


async def test_duplicate_email_409(admin):
    _, client, _, headers = admin
    r = await client.post("/users", json={"email": "BOSS@example.com", "role": "master"}, headers=headers)
    assert (r.status_code, r.json()["error"]) == (409, "email_taken")


async def test_unknown_role_is_422(admin):
    _, client, _, headers = admin
    r = await client.post("/users", json={"email": "x@example.com", "role": "admin"}, headers=headers)
    assert (r.status_code, r.json()["error"]) == (422, "validation_error")


async def test_list_users_by_role(admin):
    app, client, _, headers = admin
    await add_user(app.state.pool, "m1@example.com", "master")
    await add_user(app.state.pool, "c1@example.com", "client")
    r = await client.get("/users", params={"role": "master"}, headers=headers)
    assert [u["email"] for u in r.json()] == ["m1@example.com"]
    assert len((await client.get("/users", headers=headers)).json()) == 3


async def test_role_change_and_deactivation_revoke_refresh(admin):
    app, client, _, headers = admin
    user = await add_user(app.state.pool, "c@example.com", "client")
    for change in ({"role": "master"}, {"active": False}):
        await app.state.pool.execute(
            "INSERT INTO refresh_token (user_id, token_hash, expires_at) VALUES ($1, md5(random()::text), now() + interval '1 day')",
            user,
        )
        r = await client.patch(f"/users/{user}", json=change, headers=headers)
        assert r.status_code == 200
        assert await app.state.pool.fetchval(
            "SELECT count(*) FROM refresh_token WHERE user_id = $1 AND revoked_at IS NULL", user
        ) == 0
    assert (r.json()["role"], r.json()["active"]) == ("master", False)


async def test_last_dispatcher_guard(admin):
    _, client, dispatcher, headers = admin
    r = await client.patch(f"/users/{dispatcher}", json={"role": "client"}, headers=headers)
    assert (r.status_code, r.json()["error"]) == (409, "last_dispatcher")
    r = await client.patch(f"/users/{dispatcher}", json={"active": False}, headers=headers)
    assert (r.status_code, r.json()["error"]) == (409, "last_dispatcher")


async def test_patch_unknown_user_is_404(admin):
    _, client, _, headers = admin
    r = await client.patch("/users/7c9e6679-7425-40de-944b-e07fc1f90ae7", json={"active": False}, headers=headers)
    assert r.status_code == 404


async def test_bootstrap_dispatcher_created_once(migrated_pool):
    await ensure_bootstrap_dispatcher(migrated_pool, "first@example.com")
    await ensure_bootstrap_dispatcher(migrated_pool, "first@example.com")
    rows = await migrated_pool.fetch("SELECT email, role FROM app_user")
    assert [(r["email"], r["role"]) for r in rows] == [("first@example.com", "dispatcher")]


async def test_bootstrap_skipped_when_dispatcher_exists(migrated_pool):
    await add_user(migrated_pool, "boss@example.com", "dispatcher")
    await ensure_bootstrap_dispatcher(migrated_pool, "other@example.com")
    assert await migrated_pool.fetchval("SELECT count(*) FROM app_user") == 1


async def test_bootstrap_promotes_existing_client(migrated_pool):
    await add_user(migrated_pool, "first@example.com", "client")
    await ensure_bootstrap_dispatcher(migrated_pool, "first@example.com")
    assert await migrated_pool.fetchval("SELECT role FROM app_user") == "dispatcher"


async def test_bootstrap_runs_on_startup(db_url, auth_settings, google_key_source):
    settings = load_settings({"SERVICE_NAME": "auth", "DATABASE_URL": db_url, "RABBITMQ_URL": ""})
    app = create_app(settings, dataclasses.replace(auth_settings, bootstrap_dispatcher_email="first@example.com"), google_key_source)
    async with app.router.lifespan_context(app):
        assert await app.state.pool.fetchval("SELECT role FROM app_user WHERE email = 'first@example.com'") == "dispatcher"


async def update_in_own_tx(pool, user_id, changes):
    async with transaction(pool) as conn:
        return await update_user(conn, user_id, changes)


async def test_two_dispatchers_cannot_demote_each_other_at_once(migrated_pool):
    a = await add_user(migrated_pool, "a@example.com", "dispatcher")
    b = await add_user(migrated_pool, "b@example.com", "dispatcher")
    async with migrated_pool.acquire() as conn:
        tx = conn.transaction()
        await tx.start()
        await update_user(conn, a, {"role": "master"})
        second = asyncio.create_task(update_in_own_tx(migrated_pool, b, {"role": "master"}))
        await asyncio.sleep(0.3)
        await tx.commit()
    with pytest.raises(ApiError) as err:
        await second
    assert err.value.code == "last_dispatcher"
    assert await migrated_pool.fetchval("SELECT count(*) FROM app_user WHERE role = 'dispatcher' AND active") == 1


async def test_dev_login_absent_when_disabled(auth_app):
    _, client = auth_app
    r = await client.post("/dev/login", json={"email": "boss@example.com"})
    assert r.status_code == 404
    assert (await client.post("/dev/delete-user", json={"email": "x@example.com"})).status_code == 404


async def test_dev_delete_user_only_for_test_addresses(db_url, auth_settings, google_key_source):
    # Прибирання після наскрізних тестів: лише адреси зарезервованого домену example.com.
    settings = load_settings({"SERVICE_NAME": "auth", "DATABASE_URL": db_url, "RABBITMQ_URL": ""})
    app = create_app(settings, dataclasses.replace(auth_settings, dev_login_enabled=True), google_key_source)
    async with app.router.lifespan_context(app):
        pool = app.state.pool
        await add_user(pool, "master.e2e.1@example.com", "master")
        await add_user(pool, "real@gmail.com", "master")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as client:
            assert (await client.post("/dev/login", json={"email": "master.e2e.1@example.com"})).status_code == 200
            r = await client.post("/dev/delete-user", json={"email": "Master.E2E.1@example.com"})
            assert r.status_code == 204
            assert await pool.fetchval("SELECT count(*) FROM app_user WHERE email = 'master.e2e.1@example.com'") == 0
            assert await pool.fetchval("SELECT count(*) FROM refresh_token") == 0
            r = await client.post("/dev/delete-user", json={"email": "real@gmail.com"})
            assert (r.status_code, r.json()["error"]) == (403, "not_test_address")
            assert await pool.fetchval("SELECT count(*) FROM app_user WHERE email = 'real@gmail.com'") == 1
            assert (await client.post("/dev/delete-user", json={"email": "nobody@example.com"})).status_code == 404


async def test_dev_login_when_enabled(db_url, auth_settings, google_key_source):
    settings = load_settings({"SERVICE_NAME": "auth", "DATABASE_URL": db_url, "RABBITMQ_URL": ""})
    app = create_app(settings, dataclasses.replace(auth_settings, dev_login_enabled=True), google_key_source)
    async with app.router.lifespan_context(app):
        await add_user(app.state.pool, "boss@example.com", "dispatcher")
        await add_user(app.state.pool, "gone@example.com", "master", active=False)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as client:
            r = await client.post("/dev/login", json={"email": "Boss@example.com"})
            assert r.status_code == 200
            assert r.json()["user"]["role"] == "dispatcher"
            assert "rf_refresh" in r.headers["set-cookie"]
            assert (await client.post("/dev/login", json={"email": "nobody@example.com"})).status_code == 404
            assert (await client.post("/dev/login", json={"email": "gone@example.com"})).status_code == 403
