"""Ключ підпису, JWKS і access-токени Auth."""

import uuid

import jwt

from app.core.security import Principal, TokenVerifier
from app.keys import db_key_source, ensure_signing_key, jwks
from app.tokens import issue_access_token

ISSUER, AUDIENCE = "repairflow-auth", "repairflow"


async def test_ensure_signing_key_is_idempotent(migrated_pool):
    first = await ensure_signing_key(migrated_pool)
    second = await ensure_signing_key(migrated_pool)
    assert first.kid == second.kid
    assert await migrated_pool.fetchval("SELECT count(*) FROM signing_key") == 1


async def test_jwks_contains_only_public_part(migrated_pool):
    key = await ensure_signing_key(migrated_pool)
    document = await jwks(migrated_pool)
    assert [k["kid"] for k in document["keys"]] == [key.kid]
    jwk = document["keys"][0]
    assert (jwk["kty"], jwk["alg"], jwk["use"]) == ("RSA", "RS256", "sig")
    assert not {"d", "p", "q", "dp", "dq", "qi"} & jwk.keys()


async def test_retired_key_stays_in_jwks_for_a_day(migrated_pool):
    old = await ensure_signing_key(migrated_pool)
    await migrated_pool.execute("UPDATE signing_key SET retired_at = now() - interval '2 hours'")
    new = await ensure_signing_key(migrated_pool)
    assert new.kid != old.kid
    assert {k["kid"] for k in (await jwks(migrated_pool))["keys"]} == {old.kid, new.kid}
    await migrated_pool.execute("UPDATE signing_key SET retired_at = now() - interval '2 days' WHERE kid = $1", old.kid)
    assert {k["kid"] for k in (await jwks(migrated_pool))["keys"]} == {new.kid}


async def test_issued_token_verifies_with_template_verifier(migrated_pool):
    key = await ensure_signing_key(migrated_pool)
    user = uuid.uuid4()
    token = issue_access_token(key, user, "dispatcher", issuer=ISSUER, audience=AUDIENCE, ttl_seconds=900)
    principal = await TokenVerifier(db_key_source(migrated_pool), ISSUER, AUDIENCE).verify(token)
    assert principal == Principal(id=user, role="dispatcher")


async def test_token_has_required_claims(migrated_pool):
    key = await ensure_signing_key(migrated_pool)
    token = issue_access_token(key, uuid.uuid4(), "client", issuer=ISSUER, audience=AUDIENCE, ttl_seconds=900)
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims["exp"] - claims["iat"] == 900
    assert claims["jti"]
    assert jwt.get_unverified_header(token)["kid"] == key.kid


async def test_jwks_endpoint(auth_app):
    app, client = auth_app
    r = await client.get("/.well-known/jwks.json")
    assert r.status_code == 200
    assert r.json()["keys"][0]["kid"] == app.state.signing_key.kid
