ALTER TABLE outbox ADD COLUMN trace_context JSONB NOT NULL DEFAULT '{}'
    CHECK (jsonb_typeof(trace_context) = 'object');
