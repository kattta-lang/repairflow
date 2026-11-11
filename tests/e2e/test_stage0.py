"""Наскрізна перевірка етапу 0 на запущеному стеку.

Запуск (стек має бути піднятий, у .env — AUTH_DEV_LOGIN_ENABLED=true і
AUTH_BOOTSTRAP_DISPATCHER_EMAIL):

    docker compose --profile test run --rm --build e2e

Тести працюють як браузер — через шлюз (GATEWAY), а вхід без Google
отримують від Auth напряму зсередини мережі Docker (AUTH_INTERNAL),
бо шлюз /dev/ назовні не пропускає.
"""

import os
import re
import uuid

import httpx
import pytest

GATEWAY = os.environ["GATEWAY"]
AUTH_INTERNAL = os.environ["AUTH_INTERNAL"]
DISPATCHER = os.environ.get("BOOTSTRAP_DISPATCHER", "")
SERVICES = ["auth", "requests", "resources", "assignment"]


def dev_login(email: str) -> str:
    r = httpx.post(f"{AUTH_INTERNAL}/dev/login", json={"email": email}, timeout=10)
    assert r.status_code == 200, f"/dev/login для {email}: {r.status_code} {r.text} (AUTH_DEV_LOGIN_ENABLED=true?)"
    return r.json()["access_token"]


def dev_delete(email: str) -> None:
    """Прибрати тестового користувача (лише @example.com, лише зсередини мережі)."""
    r = httpx.post(f"{AUTH_INTERNAL}/dev/delete-user", json={"email": email}, timeout=10)
    assert r.status_code == 204, f"/dev/delete-user для {email}: {r.status_code} {r.text}"


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session")
def gw():
    with httpx.Client(base_url=GATEWAY, timeout=10) as client:
        yield client


@pytest.fixture(scope="session")
def dispatcher_token():
    assert DISPATCHER, "AUTH_BOOTSTRAP_DISPATCHER_EMAIL не задано в .env"
    return dev_login(DISPATCHER)


def test_bootstrap_dispatcher_sees_every_service(gw, dispatcher_token):
    user_ids = set()
    for service in SERVICES:
        r = gw.get(f"/api/{service}/whoami", headers=bearer(dispatcher_token))
        assert r.status_code == 200, (service, r.text)
        assert (r.json()["service"], r.json()["role"]) == (service, "dispatcher")
        user_ids.add(r.json()["user_id"])
    assert len(user_ids) == 1


def test_invited_master_has_master_role(gw, dispatcher_token):
    email = f"master.e2e.{uuid.uuid4().hex[:8]}@example.com"
    r = gw.post("/api/auth/users", json={"email": email, "role": "master"}, headers=bearer(dispatcher_token))
    assert r.status_code == 201, r.text
    master_id = r.json()["id"]
    try:
        master = dev_login(email)
        r = gw.get("/api/resources/whoami", headers=bearer(master))
        assert (r.json()["role"], r.json()["user_id"]) == ("master", master_id)
        r = gw.get("/api/auth/users", headers=bearer(master))
        assert (r.status_code, r.json()["error"]) == (403, "forbidden")
    finally:
        dev_delete(email)
    users = gw.get("/api/auth/users", headers=bearer(dispatcher_token)).json()
    assert email not in {u["email"] for u in users}


def test_gateway_hides_internal_and_dev(gw):
    assert gw.post("/api/auth/dev/login", json={"email": DISPATCHER}).status_code == 404
    assert gw.post("/api/auth/dev/delete-user", json={"email": "x@example.com"}).status_code == 404
    assert gw.post("/api/requests/internal/messages", json={}).status_code == 404
    assert gw.get("/api/assignment/metrics").status_code == 404


def test_pages_cannot_be_framed(gw):
    # Сторінки не вбудовуються в чужі сайти (clickjacking).
    for path in ("/", "/dispatcher.html"):
        assert "frame-ancestors 'none'" in gw.get(path).headers["Content-Security-Policy"], path


def test_bad_google_token_rejected(gw):
    configured = bool(gw.get("/api/auth/config").json()["google_client_id"])
    r = gw.post("/api/auth/google", json={"credential": "x"})
    expected = (401, "invalid_google_token") if configured else (503, "google_not_configured")
    assert (r.status_code, r.json()["error"]) == expected


def test_correlation_id_round_trip(gw):
    cid = str(uuid.uuid4())
    r = gw.get("/api/assignment/ready", headers={"X-Correlation-Id": cid})
    assert r.status_code == 200
    assert r.headers["X-Correlation-Id"] == cid


CANONICAL = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@pytest.mark.parametrize("sent", [None, "not-a-uuid", "-" * 36, str(uuid.uuid4()).upper()],
                         ids=["absent", "garbage", "dashes", "upper"])
def test_gateway_and_service_agree_on_canonical_id(gw, sent):
    # Шлюз пише свій рядок логу, сервіс — свій: ID мусить бути той самий.
    headers = {"X-Correlation-Id": sent} if sent else {}
    r = gw.get("/api/assignment/whoami", headers=headers)
    cid = r.headers["X-Correlation-Id"]
    assert CANONICAL.fullmatch(cid)
    assert r.json()["correlation_id"] == cid


def test_gateway_canonicalises_hex_id(gw):
    cid = str(uuid.uuid4())
    r = gw.get("/api/assignment/whoami", headers={"X-Correlation-Id": cid.replace("-", "")})
    assert r.headers["X-Correlation-Id"] == cid
    assert r.json()["correlation_id"] == cid


def test_whoami_without_token_is_401_everywhere(gw):
    for service in SERVICES:
        r = gw.get(f"/api/{service}/whoami")
        assert (r.status_code, r.json()["error"]) == (401, "unauthorized"), service
