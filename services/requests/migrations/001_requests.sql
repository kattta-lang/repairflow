-- Власні таблиці сервісу «Заявки» за docs/requests-service.md, розділ 1.
-- UUID клієнта, майстра й призначення належать іншим сервісам: FK на них немає.
CREATE TABLE request (
    id                  UUID        PRIMARY KEY,
    client_id           UUID        NOT NULL,
    correlation_id      UUID        NOT NULL,
    work_type           TEXT        NOT NULL
        CHECK (work_type IN ('electrical', 'plumbing', 'appliance')),
    urgency             TEXT        NOT NULL
        CHECK (urgency IN ('normal', 'urgent')),
    district            TEXT        NOT NULL
        CHECK (district IN (
            'shevchenkivskyi', 'kyivskyi', 'saltivskyi',
            'nemyshlianskyi', 'industrialnyi', 'slobidskyi',
            'osnovianskyi', 'kholodnohirskyi', 'novobavarskyi'
        )),
    address             TEXT        NOT NULL,
    address_key         TEXT        NOT NULL,
    description         TEXT        NOT NULL CHECK (char_length(description) <= 2000),
    contact_name        TEXT,
    contact_phone       TEXT        NOT NULL,
    preferred_from      TIMESTAMPTZ NOT NULL,
    preferred_to        TIMESTAMPTZ NOT NULL,
    status              TEXT        NOT NULL
        CHECK (status IN ('new', 'assigned', 'in_progress', 'closed', 'cancelled')),
    escalated           BOOLEAN     NOT NULL DEFAULT false,
    escalation_reason   TEXT
        CHECK (escalation_reason IN (
            'no_candidates', 'no_free_slot', 'attempts_exhausted',
            'insufficient_stock', 'unknown_material'
        )),
    assignment_id       UUID,
    attempt             INT         NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    master_id           UUID,
    master_name         TEXT,
    master_phone        TEXT,
    slot_from           TIMESTAMPTZ,
    slot_to             TIMESTAMPTZ,
    cancelled_by        TEXT        CHECK (cancelled_by IN ('client', 'dispatcher')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at           TIMESTAMPTZ,
    CONSTRAINT request_preferred_window_check CHECK (preferred_to > preferred_from)
);

-- Копія майстра й слота може бути ще відсутня, якщо assignment.accepted
-- надійшла раніше за order.issued. Статус не вимагає заповнення цих полів.
CREATE INDEX request_client_created_idx ON request (client_id, created_at DESC);
CREATE INDEX request_dispatcher_filters_idx ON request (status, district, work_type);
CREATE INDEX request_active_master_idx ON request (master_id)
    WHERE status IN ('assigned', 'in_progress');
CREATE INDEX request_address_key_idx ON request (address_key);

-- Історію застосунок лише доповнює. Однакові from_status і to_status допустимі:
-- ескалація та ігнорування застарілої події не змінюють статус заявки.
CREATE TABLE request_history (
    id              BIGSERIAL   PRIMARY KEY,
    request_id      UUID        NOT NULL REFERENCES request(id),
    from_status     TEXT        CHECK (from_status IN ('new', 'assigned', 'in_progress', 'closed', 'cancelled')),
    to_status       TEXT        CHECK (to_status IN ('new', 'assigned', 'in_progress', 'closed', 'cancelled')),
    reason          TEXT        NOT NULL
        CHECK (reason IN (
            'created', 'order_issued', 'accepted', 'rejected', 'expired',
            'escalated', 'closed', 'cancelled', 'ignored'
        )),
    actor           TEXT        NOT NULL
        CHECK (actor IN ('client', 'master', 'dispatcher', 'assignment')),
    actor_id        UUID,
    message_id      UUID,
    correlation_id  UUID        NOT NULL,
    detail          JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX request_history_request_created_idx ON request_history (request_id, created_at);
