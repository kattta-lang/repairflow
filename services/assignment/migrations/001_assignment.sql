-- Сервіс Призначення: наряд і стан саги, журнал кроків, проєкція майстрів,
-- черга диспетчера, таймаути підтвердження. Схема — docs/assignment-service.md.

CREATE TABLE assignment (
    id                       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    request_id               UUID        NOT NULL UNIQUE,
    correlation_id           UUID        NOT NULL,
    work_type                TEXT        NOT NULL CHECK (work_type IN ('electrical', 'plumbing', 'appliance')),
    urgency                  TEXT        NOT NULL CHECK (urgency IN ('normal', 'urgent')),
    district                 TEXT        NOT NULL,
    address                  TEXT        NOT NULL,
    description              TEXT        NOT NULL,
    preferred_from           TIMESTAMPTZ NOT NULL,
    preferred_to             TIMESTAMPTZ NOT NULL,
    state                    TEXT        NOT NULL CHECK (state IN
        ('PENDING', 'SLOT_RESERVED', 'ISSUED', 'ACCEPTED', 'COMPENSATING', 'FAILED', 'CANCELLED')),
    attempt                  INT         NOT NULL CHECK (attempt >= 0),
    max_attempts             INT         NOT NULL,
    master_id                UUID,
    slot_state               TEXT        NOT NULL DEFAULT 'none' CHECK (slot_state IN
        ('none', 'requested', 'reserved', 'releasing', 'released')),
    slot_id                  UUID,
    slot_from                TIMESTAMPTZ,
    slot_to                  TIMESTAMPTZ,
    materials_state          TEXT        NOT NULL DEFAULT 'none' CHECK (materials_state IN
        ('none', 'requested', 'reserved', 'releasing', 'released')),
    materials_reservation_id UUID,
    after_compensation       TEXT CHECK (after_compensation IN ('retry', 'fail', 'cancel', 'reassign')),
    reassign_to              UUID,
    failure_reason           TEXT CHECK (failure_reason IN
        ('no_candidates', 'no_free_slot', 'attempts_exhausted', 'insufficient_stock', 'unknown_material')),
    assigned_by              UUID,
    confirm_deadline         TIMESTAMPTZ,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX assignment_state_idx ON assignment (state);
-- Для підрахунку завантаження майстра.
CREATE INDEX assignment_master_load_idx ON assignment (master_id) WHERE state IN ('ISSUED', 'ACCEPTED');

-- Журнал кроків саги: лише додавання.
CREATE TABLE saga_step (
    id            BIGSERIAL PRIMARY KEY,
    assignment_id UUID        NOT NULL REFERENCES assignment (id),
    attempt       INT         NOT NULL,
    step          TEXT        NOT NULL,
    outcome       TEXT        NOT NULL CHECK (outcome IN ('sent', 'succeeded', 'failed', 'ignored')),
    message_id    UUID,
    detail        JSONB,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX saga_step_assignment_idx ON saga_step (assignment_id, id);

-- Жива копія довідника майстрів із подій master.updated.
CREATE TABLE master_projection (
    master_id       UUID PRIMARY KEY,
    version         BIGINT      NOT NULL,
    full_name       TEXT        NOT NULL,
    phone           TEXT        NOT NULL,
    specializations TEXT[]      NOT NULL,
    districts       TEXT[]      NOT NULL,
    active          BOOLEAN     NOT NULL,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX master_projection_spec_idx ON master_projection USING gin (specializations);
CREATE INDEX master_projection_district_idx ON master_projection USING gin (districts);

-- Кого не пропонувати повторно для цього наряду.
CREATE TABLE rejected_candidate (
    assignment_id UUID        NOT NULL REFERENCES assignment (id),
    master_id     UUID        NOT NULL,
    reason        TEXT        NOT NULL CHECK (reason IN ('rejected', 'expired', 'reassigned')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (assignment_id, master_id)
);

-- Черга нерозібраних заявок диспетчера.
CREATE TABLE queue_item (
    assignment_id UUID PRIMARY KEY REFERENCES assignment (id),
    priority      INT         NOT NULL,
    reason        TEXT        NOT NULL,
    enqueued_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at   TIMESTAMPTZ
);

CREATE INDEX queue_item_open_idx ON queue_item (priority DESC, enqueued_at) WHERE resolved_at IS NULL;

-- Таймаути підтвердження наряду. Таблиця — джерело правди; будить сервіс
-- Celery (ПЗ4).
CREATE TABLE scheduled_timeout (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    assignment_id UUID        NOT NULL REFERENCES assignment (id),
    attempt       INT         NOT NULL,
    fire_at       TIMESTAMPTZ NOT NULL,
    status        TEXT        NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'fired', 'cancelled'))
);

CREATE INDEX scheduled_timeout_pending_idx ON scheduled_timeout (fire_at) WHERE status = 'pending';

-- Заявки, скасовані раніше, ніж до нас дійшло request.created (порядок
-- подій не гарантовано): для такої заявки сага не починається.
CREATE TABLE cancelled_request (
    request_id   UUID PRIMARY KEY,
    cancelled_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
