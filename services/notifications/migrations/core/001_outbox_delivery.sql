-- Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
-- Стан доставки повідомлень з outbox.
--   attempts         скільки разів доставка не вдалася тимчасово
--   next_attempt_at  коли пробувати знову (експоненційна затримка, до 60 с)
--   last_error       остання помилка доставки — для розбору
--   failed_at        отримувач відхилив повідомлення остаточно (4xx):
--                    більше не надсилається, лишається для ручного розбору
ALTER TABLE outbox
    ADD COLUMN IF NOT EXISTS attempts        INT         NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS last_error      TEXT,
    ADD COLUMN IF NOT EXISTS failed_at       TIMESTAMPTZ;

DROP INDEX IF EXISTS outbox_unpublished_idx;
CREATE INDEX IF NOT EXISTS outbox_pending_idx
    ON outbox (next_attempt_at) WHERE published_at IS NULL AND failed_at IS NULL;
