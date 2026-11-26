"""ПЗ4: два споживачі, справжній RabbitMQ та конкурентні транзакції."""

import asyncio
from datetime import datetime, timezone
import json
import os
from uuid import uuid4

import aio_pika
import pytest

from app.core.amqp import AmqpConsumer, AmqpTransport, message_type
from app.core.messaging import OutboxRelay
from app.handlers import HANDLERS

pytestmark = pytest.mark.skipif(not os.getenv('AMQP_RESOURCES_URL'), reason='Потрібний окремий тестовий RabbitMQ')


async def wait(check):
    for _ in range(300):
        value = await check()
        if value:
            return value
        await asyncio.sleep(.1)
    raise AssertionError('Не дочекалися обробки AMQP')


@pytest.fixture
async def bus(svc):
    own = await aio_pika.connect_robust(os.environ['AMQP_RESOURCES_URL'])
    sender = await aio_pika.connect_robust(os.environ['AMQP_ASSIGNMENT_URL'])
    admin = await aio_pika.connect_robust(os.environ['AMQP_ADMIN_URL'])
    admin_channel = await admin.channel()
    for name in ['resources.commands', 'resources.events', 'resources.commands.dead', 'resources.events.dead', 'assignment.events']:
        await (await admin_channel.get_queue(name, ensure=False)).purge()
    consumers = []
    seen = [0, 0]
    for index in range(2):
        async def on_message(conn, message, index=index):
            seen[index] += 1
            await HANDLERS[message.routing_key](conn, message)
        consumer = AmqpConsumer(svc.pool, await own.channel(), {k: on_message for k in HANDLERS}, 'resources')
        await consumer.start()
        consumers.append(consumer)
    channel = await sender.channel(publisher_confirms=True, on_return_raises=True)
    correlation = str(uuid4())

    async def send(key, payload, mid=None, *, invalid=False):
        exchange = await channel.get_exchange('repairflow.events' if key == 'request.closed' else 'repairflow.commands', ensure=False)
        await exchange.publish(aio_pika.Message(
            body=b'{' if invalid else json.dumps(payload).encode(), message_id=str(mid or uuid4()),
            correlation_id=correlation, content_type='application/json', type=message_type(key),
            app_id='requests' if key == 'request.closed' else 'assignment',
            timestamp=datetime.now(timezone.utc), headers={'schema_version': 1},
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT), routing_key=key, mandatory=True)

    try:
        yield send, admin_channel, seen, own, correlation
    finally:
        for consumer in consumers:
            await consumer.stop()
        for connection in [own, sender, admin]:
            await connection.close()


@pytest.mark.parametrize('count', [12, 40])
async def test_parallel_slots_two_consumers_no_overlap(svc, bus, count):
    send, _, seen, _, _ = bus
    master = await svc.master()
    commands = [svc.slot([master]) for _ in range(count)]
    await asyncio.gather(*(send('reserve.slot', body) for body in commands))
    async def done(): return await svc.pool.fetchval('SELECT count(*) FROM processed_message') == count
    await wait(done)
    rows = await svc.pool.fetch("SELECT period FROM slot_booking WHERE status='reserved' ORDER BY lower(period)")
    assert len(rows) == 4
    assert all(a['period'].upper <= b['period'].lower for a, b in zip(rows, rows[1:]))
    assert sum(seen) == count and all(seen)
    assert len(await svc.events('slot.reservation_failed')) == count - 4


@pytest.mark.parametrize('count', [12, 40])
async def test_parallel_materials_never_oversell_and_compensate(svc, bus, count):
    send, _, seen, _, _ = bus
    material = await svc.material(10)
    commands = [svc.attempt(work_type='electrical', items=[{'material_id': material, 'quantity': 2}]) for _ in range(count)]
    await asyncio.gather(*(send('reserve.materials', body) for body in commands))
    async def done(): return await svc.pool.fetchval('SELECT count(*) FROM processed_message') == count
    await wait(done)
    assert await svc.pool.fetchval('SELECT reserved FROM material') == 10
    assert await svc.pool.fetchval('SELECT count(*) FROM material_reservation') == 5
    assert len(await svc.events('materials.reservation_failed')) == count - 5
    assert all(seen)
    await asyncio.gather(*(send('release.materials', {k: b[k] for k in ['assignment_id', 'attempt']}) for b in commands))
    async def released(): return await svc.pool.fetchval('SELECT count(*) FROM processed_message') == 2 * count
    await wait(released)
    assert dict(await svc.pool.fetchrow('SELECT on_hand,reserved FROM material')) == {'on_hand': 10, 'reserved': 0}


@pytest.mark.parametrize('resource', ['slot', 'materials'])
async def test_duplicates_same_attempt_and_release_before_reserve(svc, bus, resource):
    send, _, _, _, _ = bus
    body = svc.slot([await svc.master()]) if resource == 'slot' else svc.attempt(work_type='electrical', items=[{'material_id': await svc.material(10), 'quantity': 2}])
    mid = uuid4()
    await asyncio.gather(*(send('reserve.' + resource, body, mid) for _ in range(8)))
    async def processed(): return await svc.pool.fetchval('SELECT count(*) FROM processed_message') == 1
    await wait(processed)
    # Інша подія служить бар'єром після доставки дублікатів.
    await send('reserve.' + resource, body)
    async def two(): return await svc.pool.fetchval('SELECT count(*) FROM processed_message') == 2
    await wait(two)
    table = 'slot_booking' if resource == 'slot' else 'material_reservation'
    assert await svc.pool.fetchval('SELECT count(*) FROM ' + table) == 1
    newer = {**body, 'attempt': 2}
    await send('release.' + resource, {k: newer[k] for k in ['assignment_id', 'attempt']})
    async def closed(): return await svc.pool.fetchval('SELECT count(*) FROM closed_attempt') == 1
    await wait(closed)
    await send('reserve.' + resource, newer)
    async def failed(): return bool(await svc.events(resource + '.reservation_failed'))
    await wait(failed)
    assert (await svc.events(resource + '.reservation_failed'))[-1]['reason'] == 'attempt_closed'
    assert await svc.pool.fetchval('SELECT count(*) FROM ' + table) == 1


async def test_consumption_repeated_close_and_release_are_safe(svc, bus):
    send, _, _, _, _ = bus
    material = await svc.material(10)
    body = svc.attempt(work_type='electrical', items=[{'material_id': material, 'quantity': 2}])
    await send('reserve.materials', body)
    async def reserved(): return await svc.pool.fetchval('SELECT reserved FROM material') == 2
    await wait(reserved)
    closed = {'request_id': body['request_id'], 'master_id': str(uuid4()), 'closed_at': datetime.now(timezone.utc).isoformat()}
    await asyncio.gather(*(send('request.closed', closed) for _ in range(8)))
    async def consumed(): return await svc.pool.fetchval('SELECT count(*) FROM processed_message') == 9
    await wait(consumed)
    await send('release.materials', {k: body[k] for k in ['assignment_id', 'attempt']})
    async def released(): return await svc.pool.fetchval('SELECT count(*) FROM processed_message') == 10
    await wait(released)
    assert dict(await svc.pool.fetchrow('SELECT on_hand,reserved FROM material')) == {'on_hand': 8, 'reserved': 0}


async def test_poison_dlq_and_outbox_metadata(svc, bus):
    send, admin, _, own, correlation = bus
    await send('reserve.materials', {}, invalid=True)
    queue = await admin.get_queue('resources.commands.dead', ensure=False)
    async def dead(): return await queue.get(fail=False, timeout=2)
    message = await wait(dead)
    assert message.headers['x-death']
    await message.ack()
    assert await svc.pool.fetchval('SELECT count(*) FROM processed_message') == 0
    material = await svc.material(4)
    await send('reserve.materials', svc.attempt(work_type='electrical', items=[{'material_id': material, 'quantity': 2}]))
    async def done(): return await svc.pool.fetchval('SELECT count(*) FROM processed_message') == 1
    await wait(done)
    await svc.pool.execute('UPDATE outbox SET next_attempt_at=now()')
    relay = OutboxRelay(svc.pool, AmqpTransport(await own.channel(publisher_confirms=True, on_return_raises=True), 'resources'), .01)
    assert await relay.run_once() == 1
    incoming = await (await admin.get_queue('assignment.events', ensure=False)).get(timeout=5)
    assert incoming.type == 'MaterialsReserved' and incoming.app_id == 'resources'
    assert incoming.correlation_id == correlation and incoming.headers['schema_version'] == 1
    assert 'reservation_id' in json.loads(incoming.body)
    await incoming.ack()
