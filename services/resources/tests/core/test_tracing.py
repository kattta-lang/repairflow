import json
from pathlib import Path
from uuid import uuid4

from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

from app.core.messaging import publish
from app.core.migrations import apply_migrations


async def test_outbox_keeps_w3c_context_without_business_payload_changes(pool):
    await apply_migrations(pool, Path(__file__).resolve().parents[2] / 'migrations')
    span = NonRecordingSpan(SpanContext(0x12345678901234567890123456789012, 0x1234567890123456,
                                      is_remote=False, trace_flags=TraceFlags(1)))
    payload = {'request_id': str(uuid4())}
    with trace.use_span(span):
        async with pool.acquire() as conn:
            async with conn.transaction():
                await publish(conn, 'request.created', payload)
    row = await pool.fetchrow('SELECT payload,trace_context FROM outbox')
    assert json.loads(row['payload']) == payload
    assert json.loads(row['trace_context']) == {'traceparent': '00-12345678901234567890123456789012-1234567890123456-01'}
