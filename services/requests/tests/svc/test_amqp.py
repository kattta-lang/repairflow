"""Інтеграція зі справжнім брокером у виділеній тестовій мережі."""

import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import aio_pika
import httpx
import pytest

from app.core.amqp import AmqpConsumer, AmqpTransport, message_type
from app.core.config import load_settings
from app.core.correlation import get_correlation_id
from app.core.messaging import HttpTransport, OutboxRelay, TemporaryDeliveryError
from app.handlers import HANDLERS
from app.main import create_app

pytestmark = pytest.mark.skipif(not os.getenv('AMQP_TEST_URL'), reason='Потрібний ізольований RabbitMQ: AMQP_TEST_URL')


async def eventually(check):
    for _ in range(80):
        if value := await check():
            return value
        await asyncio.sleep(0.1)
    raise AssertionError('Не дочекалися результату AMQP')


@pytest.fixture
async def broker(svc):
    requests = await aio_pika.connect_robust(os.environ['AMQP_TEST_URL'])
    sender = await aio_pika.connect_robust(os.environ['AMQP_PUBLISHER_URL'])
    admin = await aio_pika.connect_robust(os.environ['AMQP_ADMIN_URL'])
    request_channel = await requests.channel(publisher_confirms=True, on_return_raises=True)
    sender_channel = await sender.channel(publisher_confirms=True, on_return_raises=True)
    admin_channel = await admin.channel()
    for name in ('requests.events', 'requests.events.dead', 'assignment.events'):
        await (await admin_channel.get_queue(name,ensure=False)).purge()
    consumer = AmqpConsumer(svc.pool, request_channel, HANDLERS, 'requests')
    await consumer.start()
    try:
        yield consumer, sender_channel, admin_channel, AmqpTransport(request_channel)
    finally:
        await consumer.stop()
        for connection in (requests, sender, admin):
            await connection.close()


async def send(channel, envelope, *, route=None, body=None):
    exchange = await channel.get_exchange('repairflow.events',ensure=False)
    return await exchange.publish(aio_pika.Message(
        body=body if body is not None else json.dumps(envelope['payload']).encode(),
        content_type='application/json',type=message_type(envelope['routing_key']),
        app_id='assignment',headers={'schema_version':1},timestamp=datetime.now(timezone.utc),
        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        message_id=envelope['message_id'], correlation_id=envelope['correlation_id'],
    ),routing_key=route or envelope['routing_key'],mandatory=True)


def envelope(svc, request_id, key='order.issued'):
    return {'routing_key':key,'message_id':str(uuid4()),'correlation_id':str(uuid4()),
            'payload':svc.payload(request_id,key)}


async def test_real_delivery_dedup_and_original_correlation(svc, broker):
    consumer, sender, admin, transport = broker
    card=await svc.create()
    event=envelope(svc,card['id'])
    seen=[]
    async def observe(conn,msg):
        seen.append(get_correlation_id())
        await HANDLERS['order.issued'](conn,msg)
    consumer.handlers={**HANDLERS,'order.issued':observe}
    await send(sender,event)
    async def assigned(): return (await svc.row(card['id']))['status']=='assigned'
    await eventually(assigned)
    await send(sender,event)
    # Додаткова подія стоїть після дубліката в тій самій черзі.
    accepted=envelope(svc,card['id'],'assignment.accepted')
    await send(sender,accepted)
    async def active(): return (await svc.row(card['id']))['status']=='in_progress'
    await eventually(active)
    assert await svc.pool.fetchval('SELECT count(*) FROM request_history')==3
    assert await svc.pool.fetchval('SELECT count(*) FROM processed_message')==2
    assert seen==[event['correlation_id']]
    history=await svc.pool.fetchrow('SELECT * FROM request_history WHERE message_id=$1',UUID(event['message_id']))
    assert history['message_id'] is not None


async def test_outbox_confirm_persistent_and_unroutable_retry(svc, broker):
    _, sender, admin, transport = broker
    await svc.create()
    await svc.pool.execute('UPDATE outbox SET next_attempt_at=now()')
    relay=OutboxRelay(svc.pool,transport,1)
    assert await relay.run_once()==1
    row=await svc.pool.fetchrow('SELECT * FROM outbox')
    assert row['published_at'] and row['failed_at'] is None
    queue=await admin.get_queue('assignment.events',ensure=False)
    message=await queue.get(timeout=5)
    assert message.delivery_mode==aio_pika.DeliveryMode.PERSISTENT
    assert message.message_id==str(row['message_id'])
    assert message.correlation_id==str(row['correlation_id'])
    assert json.loads(message.body)==json.loads(row['payload'])
    assert message.type=='RequestCreated' and message.app_id=='requests'
    assert message.headers['schema_version']==1
    assert int(message.timestamp.timestamp())==int(row['created_at'].timestamp())
    await message.ack()
    with pytest.raises(TemporaryDeliveryError):
        await transport.send('not.routed',{'routing_key':'not.routed','message_id':str(uuid4()),
                                         'correlation_id':str(uuid4()),'payload':{}})
    # Закритий канал імітує втрату з'єднання, але запис outbox не втрачається.
    await transport.channel.close()
    await svc.pool.execute('UPDATE outbox SET published_at=NULL,next_attempt_at=now()')
    assert await relay.run_once()==0
    row=await svc.pool.fetchrow('SELECT * FROM outbox')
    assert row['published_at'] is None and row['attempts']==1 and row['failed_at'] is None
    relay.transport=AmqpTransport(sender)
    await svc.pool.execute('UPDATE outbox SET next_attempt_at=now()')
    assert await relay.run_once()==1


@pytest.mark.parametrize('bad',['json','payload','routing'])
async def test_poison_goes_to_existing_dlq_without_processed_marker(svc, broker, bad):
    _, sender, admin, _=broker
    card=await svc.create()
    event=envelope(svc,card['id'])
    if bad=='payload': event['payload']={}
    if bad=='routing': event['routing_key']='assignment.accepted'
    await send(sender,event,route='order.issued',body=b'{' if bad=='json' else None)
    queue=await admin.get_queue('requests.events.dead',ensure=False)
    async def dead(): return await queue.get(fail=False,timeout=2)
    message=await eventually(dead)
    assert message.headers['x-death'] and message.message_id==event['message_id']
    await message.ack()
    assert await svc.pool.fetchval('SELECT count(*) FROM processed_message')==0
    assert (await svc.row(card['id']))['status']=='new'


async def test_transient_handler_retry_then_commit_once(svc, broker):
    consumer,sender,_,_=broker
    card=await svc.create()
    event=envelope(svc,card['id'])
    original=consumer.handlers['order.issued']
    attempts=[]
    async def flaky(conn,msg):
        attempts.append(msg.message_id)
        if len(attempts)<3: raise RuntimeError('тимчасова помилка')
        await original(conn,msg)
    consumer.handlers={**HANDLERS,'order.issued':flaky}
    await send(sender,event)
    async def assigned(): return (await svc.row(card['id']))['status']=='assigned'
    await eventually(assigned)
    assert len(attempts)==3
    assert await svc.pool.fetchval('SELECT count(*) FROM processed_message')==1



async def test_amqp_application_lifecycle_and_readiness(db_url,test_key_source):
    settings=load_settings({'SERVICE_NAME':'requests','DATABASE_URL':db_url,
        'RABBITMQ_URL':os.environ['AMQP_TEST_URL'],'MESSAGING_TRANSPORT':'amqp'})
    app=create_app(settings,key_source_factory=lambda s,p:test_key_source)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            ready=(await client.get('/ready')).json()
            assert ready['ready'] and ready['checks']['consumer']
            await app.state.broker.close()
            assert (await client.get('/ready')).status_code==503


async def test_shutdown_waits_for_handler_transaction(svc, broker):
    consumer,sender,_,_=broker
    card=await svc.create()
    started,release=asyncio.Event(),asyncio.Event()
    async def slow(conn,msg):
        started.set()
        await release.wait()
        await HANDLERS['order.issued'](conn,msg)
    consumer.handlers={**HANDLERS,'order.issued':slow}
    await send(sender,envelope(svc,card['id']))
    await asyncio.wait_for(started.wait(),timeout=5)
    stopping=asyncio.create_task(consumer.stop())
    await asyncio.sleep(.1)
    assert not stopping.done()
    release.set()
    await asyncio.wait_for(stopping,timeout=5)
    consumer.subscriptions.clear()
    assert (await svc.row(card['id']))['status']=='assigned'
    assert await svc.pool.fetchval('SELECT count(*) FROM processed_message')==1

    # Завислий транспорт не затримує завершення на цілу пачку outbox.
    sending=asyncio.Event()
    async def blocked(request):
        sending.set()
        await asyncio.Event().wait()
    async with httpx.AsyncClient(transport=httpx.MockTransport(blocked)) as http:
        await svc.pool.execute('UPDATE outbox SET next_attempt_at=now()')
        relay=OutboxRelay(svc.pool,HttpTransport(http),.01)
        relay.start()
        await asyncio.wait_for(sending.wait(),timeout=3)
        await relay.stop(timeout_seconds=.05)
    assert await svc.pool.fetchval('SELECT published_at IS NULL AND failed_at IS NULL FROM outbox')


def test_transport_configuration_is_explicit():
    for settings in ({'MESSAGING_TRANSPORT':'other'},{'MESSAGING_TRANSPORT':'amqp'}):
        with pytest.raises(ValueError):
            load_settings({'SERVICE_NAME':'requests','DATABASE_URL':'not-used',**settings})


@pytest.mark.skipif(os.getenv('AMQP_RESTART_TEST') != '1', reason='Окремий прогін із перезапуском тестового брокера')
async def test_broker_restart_restores_consumer_and_outbox(svc, broker):
    consumer,sender,admin,transport=broker
    card=await svc.create()
    envelope_before=envelope(svc,card['id'])
    # Оркестратор зупиняє тільки ізольований брокер після цього сигналу.
    signals=Path(os.environ['AMQP_RESTART_DIR'])
    signals.mkdir(exist_ok=True)
    (signals/'restart-requested').write_text('ready')
    for _ in range(300):
        if (signals/'broker-down').exists(): break
        await asyncio.sleep(.1)
    else: raise AssertionError('Оркестратор не зупинив брокер')
    await svc.pool.execute('UPDATE outbox SET next_attempt_at=now()')
    relay=OutboxRelay(svc.pool,transport,1)
    assert await relay.run_once()==0
    assert await svc.pool.fetchval('SELECT published_at IS NULL AND failed_at IS NULL FROM outbox')
    (signals/'outbox-pending').write_text('pending')
    await asyncio.wait_for(sender.ready(),timeout=60)
    # Robust consumer повинен сам повернутися, без повторного start().
    for _ in range(300):
        if (signals/'broker-up').exists(): break
        await asyncio.sleep(.1)
    await asyncio.sleep(2)
    await send(sender,envelope_before)
    async def assigned(): return (await svc.row(card['id']))['status']=='assigned'
    await eventually(assigned)
    await svc.pool.execute('UPDATE outbox SET next_attempt_at=now()')
    assert await relay.run_once()==1
    assert await svc.pool.fetchval('SELECT published_at IS NOT NULL FROM outbox')
