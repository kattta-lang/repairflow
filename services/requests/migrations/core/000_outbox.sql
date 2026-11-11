-- Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
-- Інфраструктурні таблиці: однакові за структурою, але в кожній базі свої.
-- IF NOT EXISTS: бази, створені ще з db/init на ПЗ2, лишаються робочими.

-- Transactional outbox.
-- Повідомлення пишеться сюди тією ж транзакцією, що й зміна стану; окрема
-- фонова задача доставляє непідтверджені рядки. Без цього можливий стан,
-- коли дані змінено, а повідомлення про це немає.
CREATE TABLE IF NOT EXISTS outbox (
    id              BIGSERIAL PRIMARY KEY,
    message_id      UUID        NOT NULL UNIQUE,
    correlation_id  UUID        NOT NULL,
    exchange        TEXT        NOT NULL,
    routing_key     TEXT        NOT NULL,
    payload         JSONB       NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at    TIMESTAMPTZ
);

-- Ідемпотентність споживача.
-- Доставка — щонайменше один раз, тож те саме повідомлення може прийти
-- повторно. Оброблені id зберігаються тут, і дублікат відкидається до того,
-- як змінить стан.
CREATE TABLE IF NOT EXISTS processed_message (
    message_id   UUID        PRIMARY KEY,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
