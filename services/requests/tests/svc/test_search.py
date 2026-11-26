"""ПЗ4: фільтри, межі доступу, стабільні сторінки та приватність історії."""

from uuid import UUID, uuid4

import pytest

from app.service import address_key


@pytest.mark.parametrize("value,expected", [
    ("  ВУЛ. Тестова,  1! ", "вул тестова 1"),
    ("вул\u00a0ТЕСТОВА\t1", "вул тестова 1"),
    ("вул. Тестова, 11", "вул тестова 11"),
])
def test_normalization(value, expected):
    assert address_key(value) == expected


@pytest.mark.parametrize("path", ["/requests", "/requests/by-address?address=Тестова"])
async def test_dispatcher_only(svc, path):
    assert (await svc.client.get(path)).status_code == 401
    for role in ("client", "master"):
        assert (await svc.client.get(path, headers=svc.auth(role))).status_code == 403


async def test_combined_filters_and_search(svc):
    wanted = await svc.create(description="Потрібна нова розетка")
    await svc.deliver(wanted["id"], "order.issued")
    await svc.create(work_type="plumbing", district="saltivskyi")
    params = {"status":"assigned", "work_type":"electrical", "district":"kyivskyi",
              "master_id":str(svc.master), "q":"РОЗЕТКА"}
    data = (await svc.client.get('/requests',params=params,headers=svc.auth('dispatcher'))).json()
    assert data['total'] == 1 and data['items'][0]['id'] == wanted['id']
    for key, value in {"status":"closed", "work_type":"appliance", "district":"saltivskyi", "master_id":str(uuid4())}.items():
        assert (await svc.client.get('/requests',params={**params,key:value},headers=svc.auth('dispatcher'))).json()['total'] == 0


async def test_pagination_sorting_and_empty_page(svc):
    cards = [await svc.create() for _ in range(3)]
    for c in cards:
        await svc.pool.execute("UPDATE request SET created_at='2026-01-01' WHERE id=$1", UUID(c['id']))
    expected = sorted([c['id'] for c in cards])
    pages=[]
    for offset in range(3):
        response=await svc.client.get('/requests',params={'limit':1,'offset':offset,'order':'asc'},headers=svc.auth('dispatcher'))
        assert response.status_code == 200
        data=response.json()
        assert (data['total'],data['limit'],data['offset']) == (3,1,offset)
        pages.append(data['items'][0]['id'])
    assert pages == expected
    data=(await svc.client.get('/requests',params={'offset':3},headers=svc.auth('dispatcher'))).json()
    assert data['total']==3 and data['items']==[]
    descending=(await svc.client.get('/requests',params={'sort':'updated_at'},headers=svc.auth('dispatcher'))).json()
    assert len(descending['items'])==3


@pytest.mark.parametrize('query', ['%', '_', "' OR true --", '\\'])
async def test_literal_search_not_sql_or_like_injection(svc, query):
    await svc.create()
    assert (await svc.client.get('/requests',params={'q':query},headers=svc.auth('dispatcher'))).json()['items']==[]


@pytest.mark.parametrize('params', [
    {'status':'bad'},{'work_type':'bad'},{'district':'bad'},{'master_id':'bad'},
    {'limit':0},{'limit':101},{'offset':-1},{'offset':100001},{'sort':'id;DROP TABLE request'},
    {'order':'bad'},{'q':'x'*201},{'unknown':'value'},
])
async def test_invalid_query(svc, params):
    assert (await svc.client.get('/requests',params=params,headers=svc.auth('dispatcher'))).status_code==422


async def test_address_exact_normalized_and_private(svc):
    first=await svc.create(description='Особиста інформація',contact_phone='секрет')
    # Звернення іншого клієнта за тією самою адресою.
    svc.owner=uuid4()
    second=await svc.create(address=' ВУЛ ТЕСТОВА 1 ')
    await svc.create(address='Вул. Тестова, 11')
    response=await svc.client.get('/requests/by-address',params={'address':'вул. тестова, 1'},headers=svc.auth('dispatcher'))
    assert response.status_code==200
    data=response.json()
    assert data['total']==2
    assert {x['id'] for x in data['items']}=={first['id'],second['id']}
    for item in data['items']:
        assert set(item)=={'id','work_type','urgency','district','status','created_at','updated_at','closed_at'}
    assert 'секрет' not in response.text and 'Особиста' not in response.text
    assert (await svc.client.get('/requests/by-address',params={'address':'!!!'},headers=svc.auth('dispatcher'))).status_code==422
    assert (await svc.client.get('/requests/by-address',params={'address':'інша адреса'},headers=svc.auth('dispatcher'))).json()['total']==0
