-- Auth: користувачі, refresh-токени, ключі підпису.

-- Користувачі. Паролів немає: особу підтверджує Google, роль — наша.
-- id — це sub у нашому токені й master_id в інших сервісах.
CREATE TABLE app_user (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    email       TEXT        NOT NULL UNIQUE CHECK (email = lower(email)),
    google_sub  TEXT        UNIQUE,
    full_name   TEXT,
    phone       TEXT,
    role        TEXT        NOT NULL CHECK (role IN ('client', 'master', 'dispatcher')),
    active      BOOLEAN     NOT NULL DEFAULT true,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Refresh-токени. Зберігається лише SHA-256 від токена: витік бази не дає
-- готових токенів.
CREATE TABLE refresh_token (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     UUID        NOT NULL REFERENCES app_user (id) ON DELETE CASCADE,
    token_hash  TEXT        NOT NULL UNIQUE,
    expires_at  TIMESTAMPTZ NOT NULL,
    revoked_at  TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX refresh_token_user_idx ON refresh_token (user_id);

-- Ключі підпису access-токенів. Приватний ключ не залишає цю базу;
-- інші сервіси бачать лише публічну частину через JWKS.
CREATE TABLE signing_key (
    kid          TEXT        PRIMARY KEY,
    private_pem  TEXT        NOT NULL,
    public_jwk   JSONB       NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    retired_at   TIMESTAMPTZ
);
