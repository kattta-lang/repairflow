CREATE EXTENSION IF NOT EXISTS btree_gist;

-- Власні таблиці сервісу «Ресурси» за docs/resources-service.md, розділ 1.
-- Ідентифікатори Auth, заявок і призначень зберігаються без зовнішніх FK.
CREATE TABLE master (
    id              UUID        PRIMARY KEY,
    full_name       TEXT        NOT NULL,
    phone           TEXT        NOT NULL,
    specializations TEXT[]      NOT NULL
        CHECK (specializations <@ ARRAY['electrical', 'plumbing', 'appliance']::TEXT[]),
    districts       TEXT[]      NOT NULL
        CHECK (districts <@ ARRAY[
            'shevchenkivskyi', 'kyivskyi', 'saltivskyi',
            'nemyshlianskyi', 'industrialnyi', 'slobidskyi',
            'osnovianskyi', 'kholodnohirskyi', 'novobavarskyi'
        ]::TEXT[]),
    active          BOOLEAN     NOT NULL DEFAULT true,
    version         BIGINT      NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Час тижневого графіка — місцевий Europe/Kyiv, тому TIME без часового поясу.
CREATE TABLE work_schedule (
    master_id   UUID        NOT NULL REFERENCES master(id),
    weekday     SMALLINT    NOT NULL CHECK (weekday BETWEEN 1 AND 7),
    start_time  TIME        NOT NULL,
    end_time    TIME        NOT NULL,
    PRIMARY KEY (master_id, weekday),
    CHECK (end_time > start_time)
);

CREATE TABLE slot_booking (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    master_id       UUID        NOT NULL REFERENCES master(id),
    assignment_id   UUID        NOT NULL,
    attempt         INT         NOT NULL CHECK (attempt >= 1),
    request_id      UUID        NOT NULL,
    period          TSTZRANGE   NOT NULL,
    status          TEXT        NOT NULL DEFAULT 'reserved'
        CHECK (status IN ('reserved', 'released')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    released_at     TIMESTAMPTZ,
    UNIQUE (assignment_id, attempt),
    -- Непорожній обмежений інтервал [from, to): сусідні броні дозволені.
    CONSTRAINT slot_booking_period_check CHECK (
        NOT isempty(period) AND NOT lower_inf(period) AND NOT upper_inf(period)
        AND lower_inc(period) AND NOT upper_inc(period)
    ),
    -- База гарантує відсутність накладок навіть для конкурентних транзакцій.
    CONSTRAINT slot_booking_no_overlap
        EXCLUDE USING gist (master_id WITH =, period WITH &&) WHERE (status = 'reserved')
);

CREATE TABLE material (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    sku         TEXT        UNIQUE,
    name        TEXT        NOT NULL,
    unit        TEXT        NOT NULL,
    on_hand     INT         NOT NULL DEFAULT 0 CHECK (on_hand >= 0),
    reserved    INT         NOT NULL DEFAULT 0 CHECK (reserved >= 0),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (reserved <= on_hand)
);

CREATE TABLE work_kit (
    work_type   TEXT    NOT NULL CHECK (work_type IN ('electrical', 'plumbing', 'appliance')),
    material_id UUID    NOT NULL REFERENCES material(id),
    quantity    INT     NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (work_type, material_id)
);
CREATE INDEX work_kit_material_idx ON work_kit (material_id);

CREATE TABLE material_reservation (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    assignment_id   UUID        NOT NULL,
    attempt         INT         NOT NULL CHECK (attempt >= 1),
    request_id      UUID        NOT NULL,
    status          TEXT        NOT NULL DEFAULT 'reserved'
        CHECK (status IN ('reserved', 'released', 'consumed')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at       TIMESTAMPTZ,
    UNIQUE (assignment_id, attempt)
);
CREATE INDEX material_reservation_request_idx ON material_reservation (request_id);

CREATE TABLE material_reservation_item (
    reservation_id  UUID    NOT NULL REFERENCES material_reservation(id),
    material_id     UUID    NOT NULL REFERENCES material(id),
    quantity        INT     NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (reservation_id, material_id)
);
CREATE INDEX material_reservation_item_material_idx ON material_reservation_item (material_id);

-- Окремі позначки для часу й матеріалів, навіть якщо резерву не було.
-- Відхилення запізнілих команд за цими позначками реалізують обробники M3/M4.
CREATE TABLE closed_attempt (
    assignment_id   UUID    NOT NULL,
    attempt         INT     NOT NULL CHECK (attempt >= 1),
    resource        TEXT    NOT NULL CHECK (resource IN ('slot', 'materials')),
    PRIMARY KEY (assignment_id, attempt, resource)
);
