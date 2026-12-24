from uuid import uuid4

import httpx
import pytest

from app.core.config import load_settings
from app.main import create_app


@pytest.fixture
async def svc(db_url, test_key_source):
    settings = load_settings({'SERVICE_NAME': 'notifications', 'DATABASE_URL': db_url, 'RABBITMQ_URL': ''})
    app = create_app(settings, key_source_factory=lambda s, p: test_key_source)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            yield app.state.pool, client


async def deliver(client, request_id, master_id=None, message_id=None, attempt=1):
    return await client.post('/internal/messages', json={
        'routing_key': 'order.issued', 'message_id': str(message_id or uuid4()), 'correlation_id': str(uuid4()),
        'payload': {'request_id': str(request_id), 'attempt': attempt, 'master': {'master_id': str(master_id or uuid4())}}})


async def test_message_and_business_duplicates_are_stored_once(svc):
    pool, client = svc
    rid, mid = uuid4(), uuid4()
    for message in [mid, mid, uuid4()]:
        assert (await deliver(client, rid, message_id=message)).status_code == 200
    assert await pool.fetchval('SELECT count(*) FROM notification') == 1
    assert await pool.fetchval('SELECT count(*) FROM processed_message') == 2
    await deliver(client, rid, attempt=2)
    assert await pool.fetchval('SELECT count(*) FROM notification') == 2


async def test_invalid_event_rolls_back_processed_marker(svc):
    pool, client = svc
    assert (await deliver(client, 'bad-id')).status_code == 422
    assert await pool.fetchval('SELECT count(*) FROM processed_message') == 0


async def test_master_reads_only_own_notifications(svc, make_token):
    pool, client = svc
    owner = uuid4()
    await deliver(client, uuid4(), owner)
    await deliver(client, uuid4())
    response = await client.get('/my', headers={'Authorization': 'Bearer ' + make_token(sub=owner, role='master')})
    assert response.status_code == 200 and len(response.json()) == 1
    assert not {'master_id', 'correlation_id', 'payload'} & response.json()[0].keys()
    assert (await client.get('/my')).status_code == 401


@pytest.mark.parametrize('status', [200, 503])
async def test_client_ownership_checked_via_requests(svc, make_token, monkeypatch, status):
    pool, client = svc
    rid = uuid4()
    await deliver(client, rid)
    await deliver(client, uuid4())
    original = httpx.AsyncClient
    monkeypatch.setattr('app.routes.httpx.AsyncClient', lambda **kw: original(transport=httpx.MockTransport(
        lambda req: httpx.Response(status, json=[{'id': str(rid)}]))))
    response = await client.get('/my', headers={'Authorization': 'Bearer ' + make_token(role='client')})
    assert response.status_code == status
    if status == 200:
        assert len(response.json()) == 1 and response.json()[0]['request_id'] == str(rid)


async def test_dispatcher_reads_events_and_limit_is_bounded(svc, make_token):
    pool, client = svc
    await deliver(client, uuid4())
    headers = {'Authorization': 'Bearer ' + make_token(role='dispatcher')}
    assert len((await client.get('/my', headers=headers)).json()) == 1
    assert (await client.get('/my?limit=101', headers=headers)).status_code == 422


async def test_each_escalation_of_a_request_is_stored(svc):
    # assignment.failed за контрактом несе `attempts`, а не `attempt`.
    pool, client = svc
    rid = uuid4()
    for attempts in (1, 2):
        response = await client.post('/internal/messages', json={
            'routing_key': 'assignment.failed', 'message_id': str(uuid4()), 'correlation_id': str(uuid4()),
            'payload': {'assignment_id': str(uuid4()), 'request_id': str(rid), 'attempts': attempts,
                        'reason': 'insufficient_stock'}})
        assert response.status_code == 200
    assert [r['attempt'] for r in await pool.fetch('SELECT attempt FROM notification ORDER BY attempt')] == [1, 2]


@pytest.mark.parametrize('declined', [False, True])
async def test_current_master_learns_about_cancellation(svc, make_token, declined):
    # request.cancelled не несе майстра: його визначає останній виданий наряд.
    pool, client = svc
    rid, master = uuid4(), uuid4()
    await deliver(client, rid, master)
    events = [('request.cancelled', {'request_id': str(rid)})]
    if declined:
        events.insert(0, ('assignment.rejected', {'request_id': str(rid), 'attempt': 1, 'master_id': str(master)}))
    for key, payload in events:
        await client.post('/internal/messages', json={'routing_key': key, 'message_id': str(uuid4()),
                                                      'correlation_id': str(uuid4()), 'payload': payload})
    response = await client.get('/my', headers={'Authorization': 'Bearer ' + make_token(sub=master, role='master')})
    assert ('request.cancelled' in {n['event_type'] for n in response.json()}) is not declined


@pytest.mark.parametrize("ending", ["assignment.rejected", "assignment.expired", "assignment.failed"])
async def test_late_order_and_ending_reconcile_cancellation(svc, ending):
    pool, client = svc
    rid, first, second = uuid4(), uuid4(), uuid4()

    async def event(key, **payload):
        response = await client.post("/internal/messages", json={
            "routing_key": key, "message_id": str(uuid4()), "correlation_id": str(uuid4()),
            "payload": {"request_id": str(rid), **payload}})
        assert response.status_code == 200

    async def recipient():
        return await pool.fetchval(
            "SELECT master_id FROM notification WHERE request_id=$1 AND event_type='request.cancelled'", rid)

    await event("request.cancelled")
    await deliver(client, rid, second, attempt=2)
    assert await recipient() == second
    await deliver(client, rid, first, attempt=1)
    assert await recipient() == second
    await event(ending, **({"attempts": 2} if ending == "assignment.failed" else {"attempt": 2}))
    assert await recipient() is None
