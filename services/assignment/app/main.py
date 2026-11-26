"""RepairFlow · Призначення.

Підбір виконавця й оркестрація саги видачі наряду.
Відповідальна: Катерина. Опис — docs/assignment-service.md.

    saga.py      переходи саги й підбір кандидатів
    handlers.py  повідомлення від Заявок і Ресурсів → переходи саги
    routes.py    HTTP: наряди майстра, черга диспетчера, ручне призначення
    models.py    тіла повідомлень за контрактом

Службові ендпоінти, перевірку токенів, міграції й доставку повідомлень дає
шаблон (app/core, build_app).
"""

from fastapi import FastAPI

from app.core.app import KeySourceFactory, build_app
from app.core.config import Settings
from app.handlers import make_handlers
from app.metrics import router as metrics_router
from app.routes import router
from app.saga import SagaConfig, load_saga_config


def create_app(
    settings: Settings | None = None,
    saga_config: SagaConfig | None = None,
    key_source_factory: KeySourceFactory | None = None,
) -> FastAPI:
    cfg = saga_config or load_saga_config()

    async def on_startup(app: FastAPI) -> None:
        app.state.saga_config = cfg

    return build_app(
        title="RepairFlow · Призначення",
        routers=[router, metrics_router],
        handlers=make_handlers(cfg),
        key_source_factory=key_source_factory,
        on_startup=on_startup,
        settings=settings,
    )


app = create_app()
