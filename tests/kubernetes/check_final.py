"""Живі перевірки лише namespace repairflow-final після S1–S9.

Запуск із кореня проєкту: python tests/kubernetes/check_final.py
Потрібні kubectl і локальний port-forward frontend:18080, rabbitmq:15680,
tempo:13280. Не використовує чужі namespace та не видаляє робочі дані.
"""

import base64
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import time
import urllib.error
import urllib.request
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'docs/pz5/results'
K = ['kubectl', '-n', 'repairflow-final']
APPS = ['auth', 'requests', 'resources', 'assignment', 'notifications']
RESULT = {}


def call(*args):
    return subprocess.check_output(K + list(args), text=True, encoding='utf-8')


def get(*args):
    return json.loads(call('get', *args, '-o', 'json'))


def wait(check, label, seconds=150):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            result = check()
            if result:
                return result
        except (subprocess.CalledProcessError, urllib.error.URLError, TimeoutError):
            pass
        time.sleep(1)
    raise AssertionError(label)


def pods(app):
    return [p for p in get('pods', '-l', 'app=' + app)['items'] if not p['metadata'].get('deletionTimestamp')]


def ready(p):
    return bool(p['status'].get('containerStatuses')) and all(c['ready'] for c in p['status']['containerStatuses'])


def worker_ready():
    p = subprocess.run(K + ['exec', 'deployment/assignment-worker', '--', 'celery', '-A',
                            'app.tasks:celery', 'inspect', 'ping', '--timeout=3'], capture_output=True)
    return p.returncode == 0


def python(app, source, pod=None):
    pod = pod or next(p['metadata']['name'] for p in pods(app) if ready(p))
    p = subprocess.run(K + ['exec', '-i', pod, '--', 'python', '-'], input=source.encode('utf-8'), capture_output=True)
    if p.returncode:
        raise RuntimeError(app + ': ' + p.stderr.decode('utf-8', errors='replace')[-1800:])
    return json.loads(p.stdout)


def db(app, sql):
    return python(app, f"""import asyncio,asyncpg,os,json
async def run():
 c=await asyncpg.connect(os.environ['DATABASE_URL'])
 try:print(json.dumps([dict(r) for r in await c.fetch({sql!r})],default=str))
 finally:await c.close()
asyncio.run(run())
""")


def http(url, body=None, token=None, basic=None):
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if token:headers['Authorization'] = 'Bearer ' + token
    if basic:headers['Authorization'] = 'Basic ' + base64.b64encode(basic.encode()).decode()
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as r:
        data = r.read()
        return json.loads(data) if data else None


def probe(pod):
    return python('', """import urllib.request,urllib.error,json
out={}
for path in ['health','ready']:
 try:r=urllib.request.urlopen('http://localhost:8000/'+path,timeout=3)
 except urllib.error.HTTPError as e:r=e
 out[path]={'status':r.status,'body':json.load(r)}
print(json.dumps(out))
""", pod=pod)


def replace_pod(app):
    before = pods(app)
    target = before[0]['metadata']['name']
    call('delete', 'pod', target, '--wait=false')
    wait(lambda: (len(pods(app)) == len(before) and all(ready(p) for p in pods(app))
                  and all(p['metadata']['name'] != target for p in pods(app))), app + ' не відновився')
    return target


def replay(app, key, request_id, *, poison=False):
    return python(app, f"""import asyncio,asyncpg,aio_pika,os,json
from uuid import uuid4
from datetime import datetime,timezone
from app.core.amqp import message_type
async def run():
 c=await asyncpg.connect(os.environ['DATABASE_URL'])
 row=await c.fetchrow("SELECT * FROM outbox WHERE routing_key=$1 AND payload->>'request_id'=$2 ORDER BY id DESC LIMIT 1",{key!r},{request_id!r})
 connection=await aio_pika.connect_robust(os.environ['RABBITMQ_URL'])
 try:
  channel=await connection.channel(publisher_confirms=True,on_return_raises=True)
  exchange=await channel.get_exchange('repairflow.commands' if {poison!r} else 'repairflow.events',ensure=False)
  mids=[]
  for i in range(1 if {poison!r} else 9):
   mid=str(uuid4()) if {poison!r} or i==8 else str(row['message_id']);mids.append(mid)
   routing='reserve.materials' if {poison!r} else {key!r}
   await exchange.publish(aio_pika.Message(body=b'{{' if {poison!r} else row['payload'].encode(),message_id=mid,correlation_id=str(row['correlation_id']) if row else str(uuid4()),content_type='application/json',type=message_type(routing),app_id={app!r},timestamp=datetime.now(timezone.utc),headers={{'schema_version':1}},delivery_mode=aio_pika.DeliveryMode.PERSISTENT),routing_key=routing,mandatory=True)
  print(json.dumps({{'message_ids':list(dict.fromkeys(mids))}}))
 finally:await connection.close();await c.close()
asyncio.run(run())
""")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    scenarios = json.loads((OUT/'scenarios.json').read_text(encoding='utf-8'))
    closed = next(x for x in scenarios if x['scenario'] == 'S2')
    cancelled = next(x for x in scenarios if x['scenario'] == 'S5')
    for app in APPS:
        assert len(pods(app)) == 2 and all(ready(p) for p in pods(app))
        assert http('http://127.0.0.1:18080/api/' + app + '/ready')['ready']
    print('П’ять API готові, по дві репліки.', flush=True)

    stock = db('resources', 'SELECT id,on_hand,reserved FROM material ORDER BY id')
    mids = replay('requests', 'request.closed', closed['request_id'])['message_ids']
    wait(lambda: db('resources', f"SELECT count(*) AS n FROM processed_message WHERE message_id='{mids[-1]}'")[0]['n'] == 1, 'Дублікати не оброблені')
    assert stock == db('resources', 'SELECT id,on_hand,reserved FROM material ORDER BY id')
    wait(lambda: db('notifications', f"SELECT count(*) AS n FROM notification WHERE request_id='{closed['request_id']}' AND event_type='request.closed'")[0]['n'] == 1, 'Повторні сповіщення')
    replay('assignment', 'order.issued', cancelled['request_id'])
    time.sleep(2)
    assert db('requests', f"SELECT status FROM request WHERE id='{cancelled['request_id']}'")[0]['status'] == 'cancelled'
    RESULT['duplicates'] = {'copies': 8, 'semantic_duplicate': True, 'stock_unchanged': True,
                            'notification_once': True, 'cancelled_not_reopened': True}
    print('Повторна доставка та запізніла подія безпечні.', flush=True)

    password = base64.b64decode(get('secret', 'broker-secrets')['data']['RABBITMQ_ADMIN_PASSWORD']).decode()
    basic = 'admin:' + password
    queue_url = 'http://127.0.0.1:15680/api/queues/%2F/resources.commands.dead'
    assert http(queue_url, basic=basic)['messages'] == 0
    poison = replay('assignment', 'order.issued', cancelled['request_id'], poison=True)['message_ids'][0]
    wait(lambda: http(queue_url, basic=basic)['messages'] == 1, 'DLQ не отримала повідомлення')
    received = http(queue_url + '/get', {'count': 1, 'ackmode': 'ack_requeue_false', 'encoding': 'auto'}, basic=basic)
    assert received[0]['properties']['message_id'] == poison
    RESULT['dlq'] = {'poison_rejected': True, 'own_test_message_acknowledged': True}
    print('Пошкоджене повідомлення потрапило в DLQ; власний тестовий запис підтверджено.', flush=True)

    rid = closed['request_id']
    def snapshot():
        return {
            'request': db('requests', f"SELECT status,(SELECT count(*) FROM request_history h WHERE h.request_id=r.id) AS history FROM request r WHERE id='{rid}'"),
            'stock': db('resources', 'SELECT id,on_hand,reserved FROM material ORDER BY id'),
            'assignment': db('assignment', f"SELECT state,attempt FROM assignment WHERE request_id='{rid}'"),
            'signing_key': db('auth', 'SELECT kid FROM signing_key WHERE retired_at IS NULL ORDER BY kid'),
            'notifications': db('notifications', f"SELECT count(*) AS n FROM notification WHERE request_id='{rid}'"),
        }
    before = snapshot()
    shutdown = []
    for app in APPS:
        old = pods(app)[0]['metadata']['name']
        survivor = pods(app)[1]['metadata']['name']
        logs = subprocess.Popen(K + ['logs', '-f', old], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        call('delete', 'pod', old, '--wait=false')
        assert probe(survivor)['ready']['status'] == 200
        wait(lambda: len(pods(app)) == 2 and all(ready(p) for p in pods(app)), app + ' не відновив дві репліки')
        text = logs.communicate(timeout=20)[0].decode('utf-8', errors='replace')
        assert 'Application shutdown complete' in text, app
        shutdown.extend(app + ': ' + line for line in text.splitlines() if any(x in line for x in ['Shutting down', 'Application shutdown complete']))
        print(app + ': заміна Pod, друга репліка відповідала 200.', flush=True)
    assert snapshot() == before
    (OUT/'graceful-shutdown.txt').write_text('\n'.join(shutdown), encoding='utf-8')
    RESULT['application_restarts'] = {'services': APPS, 'replicas_after': 2, 'graceful_shutdown': True, 'business_data_unchanged': True}

    for app in APPS:
        replace_pod(app + '-db')
        wait(lambda: all(probe(p['metadata']['name'])['ready']['status'] == 200 for p in pods(app)), app + ' не відновив PostgreSQL')
        print(app + ': PostgreSQL Pod замінено, PVC збережено.', flush=True)
    assert snapshot() == before
    RESULT['database_restarts'] = {'databases': APPS, 'pvc_data_preserved': True, 'signing_key_preserved': True}

    names = [p['metadata']['name'] for app in APPS for p in pods(app)]
    try:
        call('exec', 'deployment/rabbitmq', '--', 'rabbitmqctl', 'stop_app')
        states = wait(lambda: _broker_states(names), 'Readiness не відобразила відмову RabbitMQ')
        assert all(s['health']['status'] == 200 for s in states)
        RESULT['broker_stop'] = {'replicas_checked': len(names), 'health': 200, 'ready': 503}
    finally:
        call('exec', 'deployment/rabbitmq', '--', 'rabbitmqctl', 'start_app')
    wait(lambda: all(probe(n)['ready']['status'] == 200 for n in names), 'Брокер не відновився')
    replace_pod('rabbitmq')
    # RabbitMQ port-forward до старого Pod після цього треба відкрити знову.
    wait(lambda: all(probe(n)['ready']['status'] == 200 for n in names), 'Споживачі не відновилися після заміни брокера')
    consumers = call('exec', 'deployment/rabbitmq', '--', 'rabbitmqctl', 'list_consumers', 'queue_name', 'active')
    assert consumers.count('resources.commands') == 2 and consumers.count('resources.events') == 2
    assert consumers.count('requests.events') == 2 and consumers.count('assignment.events') == 2 and consumers.count('notifications.events') == 2
    replace_pod('redis')
    wait(worker_ready, 'Celery не відновився після Redis', 180)
    RESULT['broker_persistence'] = {'topology_and_users_preserved': True, 'consumers_restored': 10,
                                    'redis_pod_replaced': True, 'celery_recovered': True}
    print('RabbitMQ і Redis замінено з PVC; усі десять споживачів відновилися.', flush=True)

    expected = {}
    tables = {'auth': 'app_user', 'requests': 'request', 'resources': 'material', 'assignment': 'assignment', 'notifications': 'notification'}
    for app, table in tables.items():expected[app] = db(app, 'SELECT count(*) AS n FROM ' + table)[0]['n']
    job_name = 'backup-check-' + uuid4().hex[:8]
    call('create', 'job', '--from=cronjob/postgres-backup', job_name)
    wait(lambda: get('job', job_name)['status'].get('succeeded') == 1, 'Резервна копія не завершилася')
    cron = get('cronjob', 'postgres-backup')
    job = {'apiVersion': 'batch/v1', 'kind': 'Job', 'metadata': {'name': 'restore-check-' + uuid4().hex[:8], 'namespace': 'repairflow-final'},
           'spec': deepcopy(cron['spec']['jobTemplate']['spec'])}
    database = 'restore_check_' + uuid4().hex[:8]
    for c in job['spec']['template']['spec']['containers']:
        name = c['name']
        c['command'] = ['sh', '-ec', f'file=$(ls -1t /backups/{name}-*.dump | head -n 1); createdb -T template0 {database}; pg_restore -d {database} "$file"; rows=$(psql -d {database} -Atc "SELECT count(*) FROM {tables[name]}"); test "$rows" = "{expected[name]}"; dropdb {database}; echo "RESTORE_OK {name} $rows"']
    subprocess.run(['kubectl', 'apply', '-f', '-'], input=json.dumps(job).encode(), check=True, stdout=subprocess.DEVNULL)
    wait(lambda: get('job', job['metadata']['name'])['status'].get('succeeded') == 1, 'Відновлення резервної копії не пройшло')
    for app in APPS:
        assert 'RESTORE_OK ' + app in call('logs', 'job/' + job['metadata']['name'], '-c', app)
    RESULT['backups'] = {'databases': APPS, 'logical_backups_created': 5, 'temporary_restore_verified': 5, 'row_counts': expected}
    print('П’ять резервних копій відновлено в тимчасові бази; кількості рядків збігаються.', flush=True)
    (OUT/'resilience.json').write_text(json.dumps(RESULT, ensure_ascii=False, indent=2), encoding='utf-8')


def _broker_states(names):
    result = [probe(n) for n in names]
    return result if all(s['ready']['status'] == 503 for s in result) else None


def run_e2e(after_restart=False):
    """Скорочений deadline лише на час ізольованих перевірок; потім відновлення."""
    import xml.etree.ElementTree as ET
    suffix = '-after-restart' if after_restart else ''
    previous = get('configmap', 'assignment-config')['data']['ASSIGNMENT_CONFIRM_TIMEOUT_SECONDS']
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        wait(worker_ready, 'Celery не відповідає перед E2E', 180)
        call('patch', 'configmap', 'assignment-config', '--type=merge', '-p',
             json.dumps({'data': {'ASSIGNMENT_CONFIRM_TIMEOUT_SECONDS': '30'}}))
        call('rollout', 'restart', 'deployment/assignment')
        wait(lambda: get('deployment', 'assignment')['status'].get('updatedReplicas') == 2
             and get('deployment', 'assignment')['status'].get('availableReplicas') == 2
             and len(pods('assignment')) == 2 and all(ready(p) for p in pods('assignment')), 'Assignment rollout')
        # Rollout revision має завершитися, перш ніж почнеться тест.
        call('rollout', 'status', 'deployment/assignment', '--timeout=120s')

        name = 'final-e2e-' + uuid4().hex[:8]
        job = {'apiVersion': 'batch/v1', 'kind': 'Job', 'metadata': {'name': name, 'namespace': 'repairflow-final'},
               'spec': {'backoffLimit': 0, 'template': {'spec': {'restartPolicy': 'Never', 'automountServiceAccountToken': False,
                   'containers': [{'name': 'tests', 'image': 'repairflow-e2e:final', 'imagePullPolicy': 'IfNotPresent',
                    'command': ['sh', '-c', 'pytest -q test_pz4.py --junitxml=/tmp/e2e.xml; result=$?; cat /tmp/e2e.xml; printf "\\nRF_SCENARIOS\\n"; cat /tmp/scenarios.json; exit $result'],
                    'env': [{'name': k, 'value': v} for k, v in {'GATEWAY': 'http://frontend', 'AUTH_INTERNAL': 'http://auth:8000',
                            'BOOTSTRAP_DISPATCHER': 'dispatcher@example.com', 'RF_EVIDENCE': '/tmp/scenarios.json'}.items()]}]}}}}
        subprocess.run(['kubectl', 'apply', '-f', '-'], input=json.dumps(job).encode(), check=True, stdout=subprocess.DEVNULL)
        print('Запущено ' + name + ': S1–S9, справжні AMQP та Celery.', flush=True)
        wait(lambda: get('job', name)['status'].get('succeeded') or get('job', name)['status'].get('failed'), 'E2E не завершилися', 600)
        log = call('logs', 'job/' + name)
        xml = log[log.index('<?xml'):log.index('</testsuites>') + len('</testsuites>')]
        suite = ET.fromstring(xml).find('testsuite')
        (OUT/('e2e' + suffix + '.xml')).write_text(xml, encoding='utf-8')
        (OUT/('scenarios' + suffix + '.json')).write_text(log.split('RF_SCENARIOS', 1)[1].strip(), encoding='utf-8')
        assert suite.get('failures') == suite.get('errors') == '0', 'E2E failed; see ' + name
        print(suite.get('tests') + ' E2E успішні.', flush=True)
    finally:
        call('patch', 'configmap', 'assignment-config', '--type=merge', '-p',
             json.dumps({'data': {'ASSIGNMENT_CONFIRM_TIMEOUT_SECONDS': previous}}))
        call('rollout', 'restart', 'deployment/assignment')
        call('rollout', 'status', 'deployment/assignment', '--timeout=120s')


def observe():
    closed = next(x for x in json.loads((OUT/'scenarios.json').read_text(encoding='utf-8')) if x['scenario'] == 'S2')
    rid = closed['request_id']
    def login(email):
        return python('auth', f"""import json,urllib.request
r=urllib.request.urlopen(urllib.request.Request('http://localhost:8000/dev/login',data=json.dumps({{'email':{email!r}}}).encode(),headers={{'Content-Type':'application/json'}}))
print(json.dumps(json.load(r)['access_token']))
""")
    dispatcher = login('dispatcher@example.com')
    card = db('requests', f"SELECT client_id,master_id FROM request WHERE id='{rid}'")[0]
    users = http('http://127.0.0.1:18080/api/auth/users', token=dispatcher)
    client = login(next(u['email'] for u in users if u['id'] == card['client_id']))
    master = login(next(u['email'] for u in users if u['id'] == card['master_id']))
    client_feed = http('http://127.0.0.1:18080/api/notifications/my', token=client)
    master_feed = http('http://127.0.0.1:18080/api/notifications/my', token=master)
    assert {'request.created', 'order.issued', 'assignment.accepted', 'request.closed'} <= {e['event_type'] for e in client_feed if e['request_id'] == rid}
    assert any(e['request_id'] == rid and e['event_type'] == 'order.issued' for e in master_feed)
    stranger_email = 'check.' + uuid4().hex[:8] + '@example.com'
    http('http://127.0.0.1:18080/api/auth/users', {'email': stranger_email, 'role': 'client'}, token=dispatcher)
    assert http('http://127.0.0.1:18080/api/notifications/my', token=login(stranger_email)) == []
    targets = python('requests', """import urllib.request,json
print(json.dumps(json.load(urllib.request.urlopen('http://prometheus:9090/api/v1/targets'))['data']['activeTargets']))
""")
    api_targets = [t for t in targets if t['labels'].get('job') == 'repairflow-services']
    assert len(api_targets) == 10 and all(t['health'] == 'up' for t in targets)
    grafana_pw = base64.b64decode(get('secret', 'grafana-secrets')['data']['ADMIN_PASSWORD']).decode()
    assert http('http://127.0.0.1:13080/api/datasources/uid/prometheus/health', basic='admin:' + grafana_pw)['status'] == 'OK'
    # Tempo-плагін Grafana 11 не має CheckHealth; перевіряємо справжній запит через proxy.
    assert 'traces' in http('http://127.0.0.1:13080/api/datasources/proxy/uid/tempo/api/search?limit=1', basic='admin:' + grafana_pw)
    context = json.loads(db('requests', f"SELECT trace_context FROM outbox WHERE routing_key='request.created' AND payload->>'request_id'='{rid}'")[0]['trace_context'])
    trace_id = context['traceparent'].split('-')[1]
    trace = http('http://127.0.0.1:13280/api/traces/' + trace_id)
    batches = trace.get('batches', trace.get('resourceSpans', []))
    services = set()
    span_count = 0
    for batch in batches:
        for attr in batch.get('resource', {}).get('attributes', []):
            if attr['key'] == 'service.name':services.add(attr['value'].get('stringValue'))
        for scope in batch.get('scopeSpans', batch.get('instrumentationLibrarySpans', [])):
            span_count += len(scope.get('spans', []))
    assert {'requests', 'assignment', 'resources', 'notifications'} <= services, services
    result = {'client_notifications': True, 'master_notifications': True, 'stranger_isolation': True,
              'api_targets_up': len(api_targets), 'all_prometheus_targets_up': len(targets),
              'grafana_datasources': ['prometheus', 'tempo'], 'trace_id': trace_id,
              'trace_services': sorted(services), 'trace_span_count': span_count,
              'trace_context_persisted_in_outbox': True}
    (OUT/'observability.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


def liveness():
    before = pods('requests')
    assert len(before) == 2 and all(ready(p) for p in before)
    target, survivor = before[0], before[1]['metadata']['name']
    name = target['metadata']['name']
    status = target['status']['containerStatuses'][0]
    container_id = status['containerID'].split('://', 1)[1]
    subprocess.check_call(['docker', 'exec', 'desktop-control-plane', 'ctr', '-n', 'k8s.io',
                           'tasks', 'kill', '--signal', 'SIGSTOP', container_id])
    not_ready = False
    end = time.monotonic() + 180
    while time.monotonic() < end:
        p = get('pod', name)
        not_ready = not_ready or not ready(p)
        assert probe(survivor)['ready']['status'] == 200
        if ready(p) and p['status']['containerStatuses'][0]['restartCount'] > status['restartCount']:
            break
        time.sleep(1)
    else:
        raise AssertionError('Liveness не відновила процес')
    events = get('events', '--field-selector', 'involvedObject.name=' + name)['items']
    messages = [e['message'] for e in events if e['reason'] in ['Killing', 'Unhealthy']]
    assert not_ready and any('liveness probe' in m for m in messages)
    result = {'namespace': 'repairflow-final', 'readiness_became_false': True,
              'liveness_restarted_container': True, 'survivor_ready': 200,
              'replicas_after': 2, 'events': messages}
    (OUT/'liveness.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Liveness відновила завислу репліку; друга відповідала 200.')


if __name__ == '__main__':
    import sys
    context = subprocess.check_output(['kubectl', 'config', 'current-context'], text=True).strip()
    if context != 'docker-desktop':
        raise SystemExit('Перевірки дозволені лише в локальному context docker-desktop.')
    if '--e2e' in sys.argv:
        run_e2e('--after-restart' in sys.argv)
    elif '--observe' in sys.argv:
        observe()
    elif '--liveness' in sys.argv:
        liveness()
    else:
        main()
