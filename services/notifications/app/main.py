"""Внутрішні сповіщення ПЗ5; інтеграційне доповнення командного проєкту."""

from app.core.app import build_app
from app.handlers import HANDLERS
from app.routes import router


def create_app(settings=None, *, key_source_factory=None):
    return build_app(title="RepairFlow · Сповіщення", routers=[router], handlers=HANDLERS,
                     settings=settings, key_source_factory=key_source_factory)


app = create_app()
