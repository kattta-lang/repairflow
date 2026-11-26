"""Метрики саги читаються з БД, тому перезапуск API не обнуляє їх."""

from fastapi import APIRouter, Request, Response
from prometheus_client import CollectorRegistry, Gauge, generate_latest, CONTENT_TYPE_LATEST

router = APIRouter()


@router.get("/internal/saga-metrics", include_in_schema=False)
async def saga_metrics(request: Request):
    registry = CollectorRegistry()
    states = Gauge("assignment_saga_state", "Наряди за станами", ["state"], registry=registry)
    compensations = Gauge("assignment_compensations", "Розпочаті компенсації", ["reason"], registry=registry)
    async with request.app.state.pool.acquire() as conn:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            rows = await conn.fetch("SELECT state,count(*) AS total FROM assignment GROUP BY state")
            for row in rows:
                states.labels(row["state"]).set(row["total"])
            for row in await conn.fetch("SELECT detail->>'reason' AS reason,count(*) AS total FROM saga_step WHERE step='release_slot' AND outcome='sent' GROUP BY detail->>'reason'"):
                compensations.labels(row["reason"] or "legacy").set(row["total"])
            values = {
                "assignment_confirmation_timeouts": ("Спрацьовані таймаути", "SELECT count(*) FROM scheduled_timeout WHERE status='fired'"),
                "assignment_dispatcher_ratio": ("Частка заявок у диспетчера", "SELECT (SELECT count(*) FROM queue_item WHERE resolved_at IS NULL)::float/GREATEST(count(*),1) FROM assignment"),
                "assignment_reservation_failure_ratio": ("Частка невдалих резервувань", "SELECT count(*) FILTER(WHERE outcome='failed')::float/GREATEST(count(*),1) FROM saga_step WHERE step IN ('reserve_slot','reserve_materials') AND outcome IN ('succeeded','failed')"),
                "assignment_issue_seconds_average": ("Середній час до видачі наряду", "SELECT COALESCE(avg(EXTRACT(EPOCH FROM s.created_at-a.created_at)),0) FROM saga_step s JOIN assignment a ON a.id=s.assignment_id WHERE s.step='issue' AND s.outcome='succeeded'"),
            }
            for name, (description, sql) in values.items():
                Gauge(name, description, registry=registry).set(await conn.fetchval(sql))
    return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)
