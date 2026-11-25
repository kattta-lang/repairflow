-- A1 не змінюємо: стан поточної спроби має переживати перезапуск сервісу.
ALTER TABLE request
    ADD COLUMN attempt_finished BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN order_received BOOLEAN NOT NULL DEFAULT false;

-- Для вже наявних заявок відновлюємо ознаки з даних картки та аудиту.
UPDATE request r SET order_received = true
WHERE master_name IS NOT NULL OR EXISTS (
    SELECT 1 FROM request_history h WHERE h.request_id=r.id AND h.reason='order_issued'
    AND (h.detail->>'attempt')::int=r.attempt
);
UPDATE request r SET attempt_finished = true, order_received = false
WHERE status='new' AND (
    SELECT h.reason FROM request_history h WHERE h.request_id=r.id
    AND h.reason NOT IN ('ignored','escalated') ORDER BY h.id DESC LIMIT 1
) IN ('rejected','expired');
