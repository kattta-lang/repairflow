-- CLOSED: майстер завершив роботу (request.closed). Без цього стану прийнятий
-- наряд назавжди лишався б у списку майстра.
ALTER TABLE assignment DROP CONSTRAINT assignment_state_check;
ALTER TABLE assignment ADD CONSTRAINT assignment_state_check CHECK (state IN
    ('PENDING', 'SLOT_RESERVED', 'ISSUED', 'ACCEPTED', 'CLOSED', 'COMPENSATING', 'FAILED', 'CANCELLED'));
