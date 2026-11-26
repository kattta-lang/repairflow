CREATE TABLE notification (
    id UUID PRIMARY KEY,
    request_id UUID NOT NULL,
    attempt INT NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    event_type TEXT NOT NULL CHECK (event_type IN (
        'request.created','order.issued','assignment.accepted','assignment.rejected',
        'assignment.expired','assignment.failed','request.cancelled','request.closed'
    )),
    master_id UUID,
    correlation_id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (request_id,event_type,attempt)
);
CREATE INDEX notification_request_idx ON notification(request_id,created_at DESC);
CREATE INDEX notification_master_idx ON notification(master_id,created_at DESC);
