"""RepairFlow · Призначення.

Підбір виконавця й оркестрація саги видачі наряду.
Відповідальна: Катерина. Що реалізувати — docs/assignment-service.md.

Службові ендпоінти, перевірку токенів, міграції й доставку повідомлень дає
шаблон (app/core, build_app). Сюди додаються лише роутери сервісу й
обробники повідомлень:

    from app.routes import router
    from app.handlers import HANDLERS
    app = build_app(title=..., routers=[router], handlers=HANDLERS)
"""

from app.core.app import build_app

app = build_app(title="RepairFlow · Призначення")
