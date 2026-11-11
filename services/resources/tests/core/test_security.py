# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Перевірка токенів Auth і ролей."""

import time
import uuid

import httpx
import pytest
from fastapi import Depends, FastAPI

from app.core.correlation import CorrelationMiddleware
from app.core.errors import ApiError, install_error_handlers
from app.core.security import JwksKeySource, Principal, TokenVerifier, current_principal, require_role

ISSUER, AUDIENCE = "repairflow-auth", "repairflow"


@pytest.fixture
def verifier(test_key_source):
    return TokenVerifier(test_key_source, ISSUER, AUDIENCE)


async def test_valid_token_gives_principal(verifier, make_token):
    user = uuid.uuid4()
    principal = await verifier.verify(make_token(sub=user, role="dispatcher"))
    assert principal == Principal(id=user, role="dispatcher")


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": int(time.time()) - 10},
        {"aud": "someone-else"},
        {"iss": "accounts.google.com"},
        {"role": "admin"},
    ],
    ids=["expired", "wrong-audience", "wrong-issuer", "unknown-role"],
)
async def test_bad_tokens_rejected(verifier, make_token, claims):
    with pytest.raises(ApiError) as err:
        await verifier.verify(make_token(**claims))
    assert err.value.status == 401
    assert err.value.code == "unauthorized"


async def test_garbage_token_rejected(verifier):
    with pytest.raises(ApiError) as err:
        await verifier.verify("not-a-jwt")
    assert err.value.status == 401


async def test_unknown_kid_refetches_once_then_rejects(jwks_doc, make_token):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=jwks_doc)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    source = JwksKeySource("http://auth/jwks", client=client, min_refresh_seconds=30.0)
    v = TokenVerifier(source, ISSUER, AUDIENCE)
    for _ in range(2):
        with pytest.raises(ApiError):
            await v.verify(make_token(kid="other"))
    assert calls == 1
    # Відомий ключ береться з кешу, без нового запиту.
    await v.verify(make_token())
    assert calls == 1


async def test_auth_unreachable_is_503_not_401(make_token):
    # Auth недоступний — це не «ваш токен поганий»: 401 змусив би фронтенд
    # оновлювати сесію й викинув би користувача на вхід.
    def down(request):
        raise httpx.ConnectError("auth недоступний")

    source = JwksKeySource("http://auth/jwks", client=httpx.AsyncClient(transport=httpx.MockTransport(down)))
    v = TokenVerifier(source, ISSUER, AUDIENCE)
    for _ in range(2):  # і вдруге, у межах вікна повторних завантажень
        with pytest.raises(ApiError) as err:
            await v.verify(make_token())
        assert (err.value.status, err.value.code) == (503, "auth_unavailable")


async def test_jwks_refetched_after_refresh_window(jwks_doc, make_token):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=jwks_doc)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    source = JwksKeySource("http://auth/jwks", client=client, min_refresh_seconds=0.0)
    v = TokenVerifier(source, ISSUER, AUDIENCE)
    for _ in range(2):
        with pytest.raises(ApiError):
            await v.verify(make_token(kid="other"))
    assert calls == 2


async def test_require_role_forbids_other_roles(test_key_source, make_token):
    app = FastAPI()
    app.add_middleware(CorrelationMiddleware)
    install_error_handlers(app)
    app.state.verifier = TokenVerifier(test_key_source, ISSUER, AUDIENCE)

    @app.get("/dispatch")
    async def dispatch(p: Principal = Depends(require_role("dispatcher"))):
        return {"role": p.role}

    @app.get("/any")
    async def any_user(p: Principal = Depends(current_principal)):
        return {"id": str(p.id)}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.get("/dispatch", headers={"Authorization": f"Bearer {make_token(role='client')}"})
        assert (r.status_code, r.json()["error"]) == (403, "forbidden")
        r = await c.get("/dispatch", headers={"Authorization": f"Bearer {make_token(role='dispatcher')}"})
        assert r.status_code == 200
        r = await c.get("/any")
        assert (r.status_code, r.json()["error"]) == (401, "unauthorized")
        r = await c.get("/any", headers={"Authorization": "Basic abc"})
        assert r.status_code == 401
