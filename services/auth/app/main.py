"""RepairFlow · Auth.

Автентифікація: вхід через Google, наші ролі й токени, JWKS для інших
сервісів (docs/common-code.md, розділ 2). Службові ендпоінти, міграції й
доставку повідомлень дає шаблон (app/core, build_app).
"""

from fastapi import FastAPI

from app.core.app import build_app
from app.core.config import Settings
from app.core.security import JwksKeySource, KeySource
from app.google import GOOGLE_JWKS_URL, GoogleVerifier
from app.keys import db_key_source, ensure_signing_key
from app.routes import dev_router, router
from app.settings import AuthSettings, load_auth_settings
from app.users import ensure_bootstrap_dispatcher


def create_app(
    settings: Settings | None = None,
    auth_settings: AuthSettings | None = None,
    google_key_source: KeySource | None = None,
) -> FastAPI:
    auth = auth_settings or load_auth_settings()

    async def on_startup(app: FastAPI) -> None:
        app.state.auth_settings = auth
        app.state.signing_key = await ensure_signing_key(app.state.pool)
        app.state.google_verifier = GoogleVerifier(
            auth.google_client_id, google_key_source or JwksKeySource(GOOGLE_JWKS_URL)
        )
        await ensure_bootstrap_dispatcher(app.state.pool, auth.bootstrap_dispatcher_email)

    return build_app(
        title="RepairFlow · Auth",
        routers=[router, dev_router] if auth.dev_login_enabled else [router],
        # Власні токени Auth перевіряє за ключами зі своєї бази, а не через HTTP до себе.
        key_source_factory=lambda s, pool: db_key_source(pool),
        on_startup=on_startup,
        settings=settings,
    )


app = create_app()
