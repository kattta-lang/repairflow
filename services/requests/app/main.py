"""RepairFlow · Заявки.

Життєвий цикл заявки від створення до закриття, статуси, історія змін.
Відповідальний: Андрій. Що реалізувати — docs/requests-service.md.

Службові ендпоінти, перевірку токенів, міграції й доставку повідомлень дає
шаблон (app/core, build_app). Сюди додаються лише роутери сервісу й
обробники повідомлень:

    from app.routes import router
    from app.handlers import HANDLERS
    app = build_app(title=..., routers=[router], handlers=HANDLERS)
"""

from app.core.app import build_app
from app.handlers import HANDLERS
from app.routes import router


def create_app(settings=None, *, key_source_factory=None):
    return build_app(title="RepairFlow · Заявки", routers=[router], handlers=HANDLERS,
                     settings=settings, key_source_factory=key_source_factory)


app = create_app()
