"""ПЗ4: таймери, компенсації та гонки з діями майстра."""

import asyncio
from uuid import uuid4

import pytest

from app import saga


async def due(svc):
    await svc.pool.execute("UPDATE scheduled_timeout SET fire_at=now()-interval '1 second'")
    return await svc.pool.fetchval("SELECT id FROM scheduled_timeout ORDER BY fire_at LIMIT 1")


async def expire(svc, timeout_id):
    async with svc.pool.acquire() as conn:
        async with conn.transaction():
            return await saga.expire_confirmation(conn, svc.app.state.saga_config, timeout_id)


async def test_timeout_compensates_then_tries_another_master(svc):
    request_id, first = await svc.issued()
    second = await svc.add_master()
    assert await expire(svc, await due(svc))
    a = await svc.row(request_id)
    assert a['state'] == 'COMPENSATING'
    assert (await svc.sent('assignment.expired'))[0]['master_id'] == str(first)
    assert await svc.pool.fetchval('SELECT reason FROM rejected_candidate') == 'expired'
    assert await svc.pool.fetchval('SELECT status FROM scheduled_timeout') == 'fired'
    await svc.released(request_id, 'slot')
    await svc.released(request_id, 'materials')
    assert (await svc.row(request_id))['attempt'] == 2
    assert (await svc.sent('reserve.slot'))[-1]['candidates'] == [str(second)]


async def test_concurrent_duplicate_timers_fire_only_once(svc):
    await svc.issued()
    timer = await due(svc)
    assert sum(await asyncio.gather(*(expire(svc, timer) for _ in range(8)))) == 1
    assert len(await svc.sent('assignment.expired')) == 1
    assert len(await svc.sent('release.slot')) == 1


async def test_early_or_missing_timer_changes_nothing(svc):
    rid, _ = await svc.issued()
    timer = await svc.pool.fetchval('SELECT id FROM scheduled_timeout')
    assert not await expire(svc, timer)
    assert not await expire(svc, uuid4())
    assert (await svc.row(rid))['state'] == 'ISSUED'


@pytest.mark.parametrize('action', ['accept', 'reject', 'cancel'])
async def test_cancelled_timer_cannot_change_the_saga(svc, action):
    rid, master = await svc.issued()
    a = await svc.row(rid)
    if action == 'cancel':
        await svc.deliver('request.cancelled', {'request_id': str(rid), 'cancelled_by': 'client', 'cancelled_at': '2026-11-26T12:00:00Z'})
    else:
        r = await svc.call('POST', f"/assignments/{a['id']}/{action}", 'master', master,
                           json={'reason': 'Не встигаю'} if action == 'reject' else None)
        assert r.status_code == 200
    assert not await expire(svc, await due(svc))
    assert not await svc.sent('assignment.expired')


async def test_timer_of_old_attempt_is_ignored(svc):
    rid, _ = await svc.issued()
    timer = await due(svc)
    await svc.pool.execute('UPDATE assignment SET attempt=2 WHERE request_id=$1', rid)
    assert not await expire(svc, timer)
    assert await svc.pool.fetchval('SELECT status FROM scheduled_timeout') == 'cancelled'


async def test_last_attempt_expires_and_escalates(svc):
    rid, _ = await svc.issued()
    await svc.pool.execute('UPDATE assignment SET max_attempts=1')
    await expire(svc, await due(svc))
    await svc.released(rid, 'slot')
    await svc.released(rid, 'materials')
    assert (await svc.row(rid))['failure_reason'] == 'attempts_exhausted'
    assert await svc.pool.fetchval('SELECT reason FROM queue_item') == 'attempts_exhausted'


async def test_accept_after_deadline_is_rejected_even_before_worker(svc):
    rid, master = await svc.issued()
    a = await svc.row(rid)
    await svc.pool.execute("UPDATE assignment SET confirm_deadline=now()-interval '1 second'")
    r = await svc.call('POST', f"/assignments/{a['id']}/accept", 'master', master)
    assert r.status_code == 409 and r.json()['error'] == 'confirmation_expired'


async def test_reassign_waits_for_both_compensations(svc):
    rid, first = await svc.issued()
    second = await svc.add_master()
    a = await svc.row(rid)
    r = await svc.call('POST', f"/assignments/{a['id']}/reassign", 'dispatcher', json={'master_id': str(second)})
    assert r.status_code == 200 and r.json()['state'] == 'COMPENSATING'
    assert (await svc.sent('assignment.rejected'))[0]['reason'] == 'reassigned'
    assert not await expire(svc, await due(svc))
    await svc.released(rid, 'materials')
    assert (await svc.row(rid))['state'] == 'COMPENSATING'
    await svc.released(rid, 'slot')
    assert (await svc.sent('reserve.slot'))[-1]['candidates'] == [str(second)]
    assert (await svc.row(rid))['attempt'] == 2


@pytest.mark.parametrize('role', ['client', 'master'])
async def test_reassign_is_dispatcher_only(svc, role):
    rid, _ = await svc.issued()
    a = await svc.row(rid)
    r = await svc.call('POST', f"/assignments/{a['id']}/reassign", role, json={'master_id': str(uuid4())})
    assert r.status_code == 403


async def test_reassign_cannot_move_accepted_work(svc):
    rid, master = await svc.issued()
    a = await svc.row(rid)
    await svc.call('POST', f"/assignments/{a['id']}/accept", 'master', master)
    r = await svc.call('POST', f"/assignments/{a['id']}/reassign", 'dispatcher', json={'master_id': str(await svc.add_master())})
    assert r.status_code == 409


async def test_saga_metrics_are_derived_from_database(svc):
    await svc.issued()
    await expire(svc, await due(svc))
    r = await svc.client.get('/internal/saga-metrics')
    assert r.status_code == 200
    assert 'assignment_confirmation_timeouts 1.0' in r.text
    assert 'assignment_saga_state{state="COMPENSATING"} 1.0' in r.text
    assert 'assignment_compensations{reason="retry"} 1.0' in r.text
