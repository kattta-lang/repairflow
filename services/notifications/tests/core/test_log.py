# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Логи: JSON з correlation_id, зокрема рядки самого uvicorn."""

import json
import logging
import logging.config

import pytest
from uvicorn.config import LOGGING_CONFIG

from app.core.correlation import set_correlation_id
from app.core.log import setup_logging

CID = "3f1c2a9e-7b4d-4e8a-9c1f-0a2b3c4d5e6f"
NAMES = ("", "uvicorn", "uvicorn.error", "uvicorn.access")


@pytest.fixture
def restore_logging():
    saved = {n: (logging.getLogger(n).handlers[:], logging.getLogger(n).propagate, logging.getLogger(n).level) for n in NAMES}
    yield
    for name, (handlers, propagate, level) in saved.items():
        logger = logging.getLogger(name)
        logger.handlers[:] = handlers
        logger.propagate = propagate
        logger.setLevel(level)


def json_lines(text):
    out = []
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def test_uvicorn_access_log_is_json_with_correlation_id(restore_logging, capsys):
    logging.config.dictConfig(LOGGING_CONFIG)  # так uvicorn налаштовує себе до старту застосунку
    setup_logging("probe", "info")
    token = set_correlation_id(CID)
    try:
        logging.getLogger("uvicorn.access").info('%s - "%s %s HTTP/%s" %d', "10.0.0.1:5000", "GET", "/health", "1.1", 200)
    finally:
        token.var.reset(token)
    access = [e for e in json_lines(capsys.readouterr().out) if e.get("logger") == "uvicorn.access"]
    assert len(access) == 1
    assert access[0]["correlation_id"] == CID
    assert access[0]["service"] == "probe"
    assert '"GET /health HTTP/1.1" 200' in access[0]["message"]
