# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Correlation ID і єдиний формат помилок."""

import re

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from app.core.correlation import CORRELATION_HEADER, CorrelationMiddleware, get_correlation_id
from app.core.errors import ApiError, install_error_handlers

UUID = "3f1c2a9e-7b4d-4e8a-9c1f-0a2b3c4d5e6f"


class Body(BaseModel):
    n: int


def make_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(CorrelationMiddleware)
    install_error_handlers(app)

    @app.get("/cid")
    async def cid():
        return {"cid": get_correlation_id()}

    @app.get("/conflict")
    async def conflict():
        raise ApiError(409, "conflict", "вже існує")

    @app.get("/boom")
    async def boom():
        raise RuntimeError("secret")

    @app.post("/body")
    async def body(b: Body):
        return b

    return app


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=make_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_valid_header_is_kept(client):
    r = await client.get("/cid", headers={CORRELATION_HEADER: UUID})
    assert r.headers[CORRELATION_HEADER] == UUID
    assert r.json()["cid"] == UUID


@pytest.mark.parametrize("header", [None, "<script>alert(1)</script>", "-" * 32])
async def test_missing_or_garbage_header_is_replaced(client, header):
    headers = {CORRELATION_HEADER: header} if header else {}
    r = await client.get("/cid", headers=headers)
    cid = r.headers[CORRELATION_HEADER]
    assert re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", cid)
    assert r.json()["cid"] == cid


@pytest.mark.parametrize("header", [UUID.replace("-", ""), UUID.upper()], ids=["hex", "upper"])
async def test_other_uuid_spellings_become_canonical(client, header):
    # Один запит — один рядок для grep у логах усіх сервісів.
    r = await client.get("/cid", headers={CORRELATION_HEADER: header})
    assert r.headers[CORRELATION_HEADER] == UUID
    assert r.json()["cid"] == UUID


async def test_api_error_body(client):
    r = await client.get("/conflict", headers={CORRELATION_HEADER: UUID})
    assert r.status_code == 409
    assert r.json() == {"error": "conflict", "message": "вже існує", "correlation_id": UUID}


async def test_unhandled_exception_hides_details(client):
    r = await client.get("/boom")
    assert r.status_code == 500
    assert r.json()["error"] == "internal_error"
    assert "secret" not in r.text
    assert r.json()["correlation_id"] == r.headers[CORRELATION_HEADER]


async def test_validation_error_code(client):
    r = await client.post("/body", json={"n": "not a number"})
    assert r.status_code == 422
    assert r.json()["error"] == "validation_error"


async def test_unknown_route_is_not_found(client):
    r = await client.get("/nope")
    assert r.status_code == 404
    assert r.json()["error"] == "not_found"
