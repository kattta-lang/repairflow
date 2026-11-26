# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Логи у форматі JSON: один об'єкт на рядок.

Кожен рядок містить correlation_id, тож
    docker compose logs | grep <cid>
показує весь шлях одного запиту через усі сервіси.
"""

import json
import logging
import sys
from datetime import datetime, timezone

from .correlation import get_correlation_id


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str):
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname.lower(),
            "service": self.service,
            "correlation_id": get_correlation_id(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def setup_logging(service: str, level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    # uvicorn ще до старту застосунку ставить власні обробники (простий
    # текст без correlation ID) — його рядки йдуть у той самий JSON.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers[:] = []
        logger.propagate = True
