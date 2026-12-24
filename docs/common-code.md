# Спільна частина коду — проєкт

Інтеграція ПЗ5 додає необов’язковий `app/core/tracing.py`: конфігурація
OTLP через `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, інструментація FastAPI,
HTTPX, asyncpg та aio-pika. Без endpoint трасування вимкнено. Новий файл
`migrations/core/002_outbox_trace.sql` зберігає W3C-контекст між HTTP-транзакцією
та фоновим relay; застосовані міграції не переписуються. Контекст передається
в AMQP-заголовках, payload бізнес-подій не змінюється. Correlation ID також
додається до span. Зміни виконано спочатку в шаблоні й синхронізовано у всі
п’ять сервісів, включно з Notifications; `sync_template.py --check` перевіряє їх.

Етап 0 плану ПЗ3 ([plan-pz3.md](plan-pz3.md)): задачі K1–K3. Цей документ
фіксує рішення до написання коду (розділ 7) і описує, як користуватися
шаблоном (розділ 6). Етап 0 реалізовано й перевірено 2026-11-11.

## 1. Що входить

- **Auth** — сервіс автентифікації з ролями (K1).
- **Шаблон сервісу** — однаковий набір модулів у кожному з чотирьох
  сервісів (K2). Це копія, а не спільна бібліотека: сервіси не залежать
  один від одного навіть на рівні коду.
- **Каркас фронтенду** — вхід, меню за роллю, `api.js` (K3).

## 2. Auth

Вхід — через обліковий запис Google (OpenID Connect). Google лише
підтверджує, хто користувач; ролі й токени, з якими працюють сервіси, —
наші. Паролів у системі немає взагалі: нічого хешувати, скидати чи
захищати від перебору.

### Як відбувається вхід

1. Сторінка показує кнопку «Увійти з Google» (Google Identity Services).
   Google повертає сторінці підписаний ID-токен.
2. Сторінка надсилає його на `POST /api/auth/google`.
3. Auth перевіряє ID-токен за публічними ключами Google: підпис, `iss`
   (`accounts.google.com`), `aud` = наш `GOOGLE_CLIENT_ID`, `exp`,
   `email_verified = true`.
4. Auth знаходить користувача за `google_sub` або, при першому вході, за
   email; новий — створюється з роллю `client`.
5. Auth видає **власні** токени (нижче). Токен Google далі ніде не
   використовується: сервіси бачать лише наші токени з нашою роллю.

Client secret для цього потоку не потрібен — лише Client ID, який не є
секретом.

### Дані (база `auth`)

| Таблиця | Колонки | Примітка |
|---|---|---|
| `app_user` | `id` UUID PK, `email` UNIQUE (нижній регістр), `google_sub` UNIQUE NULL, `full_name`, `phone`, `role` CHECK (`client`, `master`, `dispatcher`), `active`, `created_at`, `updated_at` | `id` — це `sub` у нашому токені й `master_id` в інших сервісах. `google_sub` заповнюється при першому вході |
| `refresh_token` | `id` UUID PK, `user_id` FK, `token_hash` UNIQUE, `expires_at`, `revoked_at`, `revoke_reason` CHECK (`rotated`, `logout`, `admin`, `reuse`), `created_at` | Зберігається лише SHA-256 від токена; причина відкликання відрізняє крадіжку від звичайного виходу |
| `signing_key` | `kid` PK, `private_pem`, `public_jwk` JSONB, `created_at`, `retired_at` | Приватний ключ не залишає базу Auth |

### Токени

- **Access** — JWT RS256, 15 хв (`ACCESS_TOKEN_TTL_SECONDS`). Claims:
  `sub`, `role`, `iss = repairflow-auth`, `aud = repairflow`, `iat`, `exp`,
  `jti`; у заголовку `kid`.
- **Refresh** — випадковий рядок 256 біт, 14 днів, у cookie `HttpOnly`,
  `SameSite=Strict`, `Path=/api/auth`. JavaScript його не бачить, тож
  XSS не може його вкрасти. Кожен `/refresh` видає новий і відкликає старий
  (`rotated`). Повтор ротованого токена пізніше ніж за 30 с — ознака
  крадіжки: відкликаються всі refresh-токени користувача (`refresh_reused`).
  Повтор у межах 30 с — дві вкладки оновили сесію одночасно: `401
  refresh_race` без відкликання, cookie лишається. Токен, відкликаний
  виходом чи диспетчером, просто недійсний (`invalid_refresh`). Будь-яка
  інша невдача `/refresh` прибирає cookie.
- **Ключ підпису** генерується під час першого старту, якщо в `signing_key`
  немає активного. Секретних файлів на диску немає.
- **JWKS** — `GET /.well-known/jwks.json`: публічні ключі (активний і
  нещодавно виведені). Сервіси беруть його всередині мережі з
  `http://auth:8000/.well-known/jwks.json`.

### Ролі й облікові записи

- **Клієнт** — будь-хто з Google-акаунтом: перший вхід створює користувача
  з роллю `client`.
- **Майстер і диспетчер** — лише за запрошенням: диспетчер заздалегідь
  створює користувача з email і роллю (`POST /users`); при першому вході
  з цим email Google-акаунт прив'язується до запису. Самостійно отримати
  роль диспетчера неможливо.
- Запис майстра створюється до першого входу, тож його `id` відомий одразу:
  диспетчер у тому самому кроці додає майстра в Ресурси з цим `id`.
- **Перший диспетчер** — email з `AUTH_BOOTSTRAP_DISPATCHER_EMAIL`:
  запрошення створюється під час старту, якщо диспетчерів ще немає.
- Деактивація чи зміна ролі (`PATCH /users/{id}`, у диспетчерській — кнопка
  й вибір ролі в таблиці) відкликає refresh-токени: наступний вхід — уже з
  новою роллю. Виданий access доживає не більше 15 хв — ціна перевірки
  токена без запиту до Auth. Власну роль диспетчер у таблиці не змінює. Вимкнення й зміна ролі — після підтвердження.

### Вхід для тестів

Наскрізні сценарії й seed-скрипт не можуть пройти вхід через Google. Для
них — `POST /dev/login {email}`: видає наші токени існуючому
користувачу без Google. Ендпоінт:

- вмикається лише змінною `AUTH_DEV_LOGIN_ENABLED=true` (за замовчуванням
  вимкнено, у k3s не вмикається ніколи);
- назовні недоступний навіть увімкненим: шлюз блокує `/api/auth/dev/`, а
  тести й seed звертаються до `auth:8000` зсередини мережі Docker.

З тими самими обмеженнями працює `POST /dev/delete-user {email}` —
прибирання після тестів, лише для адрес `@example.com`. Тести створюють
користувачів саме в цьому домені.

### API

| Метод і шлях | Хто | Що робить |
|---|---|---|
| `POST /google` | будь-хто | ID-токен Google → наш access у тілі, refresh у cookie |
| `POST /refresh` | власник cookie | Нова пара токенів; `refresh_race` — повторити за мить (робить `api.js`) |
| `POST /logout` | автентифікований | Відкликати refresh |
| `GET /me` | автентифікований | Профіль і роль |
| `POST /users` | dispatcher | Запросити майстра чи диспетчера за email |
| `GET /users?role=` | dispatcher | Список користувачів |
| `PATCH /users/{id}` | dispatcher | Змінити дані, роль, деактивувати |
| `GET /.well-known/jwks.json` | будь-хто | Наші публічні ключі |
| `GET /config` | будь-хто | Client ID Google для кнопки входу на сторінці |
| `POST /dev/login` | лише мережа Docker, лише з прапорцем | Вхід для тестів |
| `POST /dev/delete-user` | лише мережа Docker, лише з прапорцем | Видалити тестового користувача (`@example.com`) |

### Що потрібно в Google Cloud (один раз)

1. Проєкт у Google Cloud Console.
2. OAuth consent screen: тип External, назва застосунку, scope лише
   `openid`, `email`, `profile`. У режимі Testing увійти можуть лише
   додані тестові користувачі; для базових scope застосунок можна
   перевести в production без перевірки Google.
3. Credentials → OAuth client ID → Web application; Authorized JavaScript
   origins: `http://localhost:8080` (на ПЗ5 — ще адреса в k3s).
4. Client ID — у `.env` як `GOOGLE_CLIENT_ID`.

Обмеження: вхід потребує інтернету, зокрема на захисті.

## 3. Шаблон сервісу

```
templates/service/            канонічна копія; у сервіси її копіює scripts/sync_template.py
  app/core/
    app.py          build_app(): FastAPI, lifespan (пул, міграції, ключі, доставка outbox),
                    /health, /ready, /metrics, /whoami, /internal/messages
    config.py       налаштування зі змінних оточення
    security.py     перевірка JWT за JWKS; current_principal, require_role(...)
    correlation.py  correlation ID: заголовок → контекст → логи й повідомлення
    log.py          JSON-логи з correlation_id
    db.py           пул asyncpg, transaction()
    migrations.py   застосування migrations/core/*.sql, потім migrations/*.sql
    messaging.py    publish() в outbox; OutboxRelay; прийом /internal/messages
    errors.py       ApiError і єдиний формат помилок
  migrations/core/  outbox, processed_message, стан доставки
  tests/conftest.py, tests/core/   фікстури й тести самого шаблону
  Dockerfile        стадії base → test → runtime
```

| Модуль | Поведінка |
|---|---|
| `security.py` | JWKS завантажується при першій перевірці й повторно при невідомому `kid` (не частіше ніж раз на 30 с). Перевіряються підпис RS256, `iss`, `aud`, `exp`. `current_principal` повертає `id` і `role`; `require_role("dispatcher")` — залежність FastAPI, що дає `403` для інших ролей. Перевірки на рівні об'єкта («наряд мій?») — у коді сервісу. Якщо ключі Auth отримати не вдалося — `503 auth_unavailable`, а не `401`: клієнт не втрачає сесію через збій Auth |
| `correlation.py` | Бере `X-Correlation-Id` (його гарантує шлюз), кладе в контекст; він потрапляє в кожен рядок логу й у кожне повідомлення. Формат завжди канонічний — `8-4-4-4-12` малими літерами — і в шлюзі, і в сервісах, тож один `grep` знаходить запит усюди |
| `migrations.py` | На старті застосовує нові файли з `migrations/` у транзакції й записує в `schema_migrations`; `pg_advisory_lock` не дає двом екземплярам мігрувати одночасно. Змінений уже застосований файл (контрольна сума SHA-256) зупиняє старт сервісу |
| `messaging.py` | `publish(conn, routing_key, payload)` пише в `outbox` у транзакції зміни стану. Фонова задача доставляє записи outbox: на ПЗ3 — HTTP на `/internal/messages` отримувачів за таблицею контракту, на ПЗ4 — у RabbitMQ. Кожне повідомлення бронюється короткою транзакцією (lease 30 с) і надсилається поза нею; тимчасова відмова — повтор через 2, 4 … 60 с від спроби, `4xx` — `failed_at`. Кількох отримувачів повідомлення досягає незалежно: відмова одного не зупиняє інших. Прийом: перевірка конверта, запис `message_id` у `processed_message` і обробник — однією транзакцією; дублікат — `200` без повторної обробки. Повідомлення, адресоване сервісу за контрактом, для якого обробника ще немає, — `503 handler_not_ready`: воно чекає в outbox відправника |
| `errors.py` | Відповідь з помилкою: `{"error": "<код>", "message": "...", "correlation_id": "..."}` |

Логи — JSON-рядки з `service`, `level`, `correlation_id`, тож
`docker compose logs | grep <cid>` показує весь шлях заявки — зокрема
рядки доступу uvicorn (`"logger": "uvicorn.access"`) і доставку outbox.

Нові залежності: `PyJWT[crypto]` (наші токени й перевірка ID-токена Google
через його JWKS) і `httpx`. Версії закріплюються точно, як решта.

## 4. Каркас фронтенду

Статичні сторінки без збірки в тому самому nginx, на **Bootstrap 5**
(вигляд: навігація, таблиці, позначки статусів, модальні форми) і
**Alpine.js** (шаблони прямо в HTML: цикли, умови, прив'язка форм).
Файли обох бібліотек лежать у `frontend/vendor/` із закріпленими версіями
— без CDN і без Node. Єдиний зовнішній скрипт — Google Identity Services,
його Google дозволяє завантажувати лише зі свого домену.

- `index.html` — вхід через Google; якщо вже увійшли — перехід на сторінку
  своєї ролі;
- `client.html`, `master.html`, `dispatcher.html` — розділи за роллю;
  кожен власник додає в них свої екрани (A5, M6, K8);
- `js/api.js` — обгортка над `fetch`: access-токен лише в пам'яті сторінки,
  заголовок `Authorization`, новий `X-Correlation-Id` на кожну дію
  користувача, одноразове оновлення токена на `401`. Оновлення впорядковано
  між вкладками (Web Lock `rf-refresh`), тож кілька відкритих вкладок не
  розлогінюють одна одну;
- `js/layout.js` — спільна навігація за роллю, вихід, показ помилок; якщо
  сесію втрачено (оновити не вдалося), — перехід на сторінку входу. Якщо
  вихід не вдався (Auth недоступний), сторінка лишається з повідомленням:
  cookie ще жива, і вхід одразу впустив би назад.

## 5. Порядок реалізації

1. Шаблон (K2) у всіх чотирьох сервісах — з ним інші вже можуть писати
   ендпоінти, перевіряючи токени.
2. Auth (K1) — повний цикл входу.
3. Каркас фронтенду (K3).
4. Наскрізна перевірка: вхід диспетчером → `/me` → захищений ендпоінт
   кожного сервісу відповідає за роллю.

## 6. Як користуватися шаблоном

Свій сервіс — це лише ваші файли поверх спільної основи:

```
services/<сервіс>/
  app/main.py          app = build_app(title=..., routers=[router], handlers=HANDLERS)
  app/routes.py        ваші ендпоінти
  app/handlers.py      ваші обробники повідомлень
  migrations/001_….sql ваші таблиці (core/ — з шаблону)
  tests/svc/           ваші тести і, за потреби, tests/svc/conftest.py
```

**Ендпоінт із перевіркою ролі й повідомленням іншим сервісам.** Зміна
стану й `publish` — в одній транзакції; доставку отримувачу (на ПЗ3 —
HTTP, на ПЗ4 — RabbitMQ) робить шаблон.

```python
from fastapi import APIRouter, Depends, Request

from app.core.db import transaction
from app.core.errors import ApiError
from app.core.messaging import publish
from app.core.security import Principal, require_role

router = APIRouter()


@router.post("/requests", status_code=201)
async def create_request(body: NewRequest, request: Request, user: Principal = Depends(require_role("client"))):
    async with transaction(request.app.state.pool) as conn:
        request_id = await conn.fetchval("INSERT INTO request (...) VALUES (...) RETURNING id", ...)
        await publish(conn, "request.created", {"request_id": str(request_id), ...})
    return {"id": str(request_id)}
```

`user.id` — це `sub` токена: для майстра він дорівнює `master_id`.
Помилка для людини — `raise ApiError(409, "already_closed", "Заявку вже закрито")`.

**Обробник повідомлення.** Повторна доставка відкидається автоматично;
неприйнятне повідомлення — `MessageRejected` (відправник більше його не
надсилає). Поки обробника ще немає, а сусід уже надсилає, повідомлення
не губляться: сервіс відповідає `503 handler_not_ready`, і відправник
повторює щонайрідше раз на хвилину, доки обробник не з'явиться.

```python
from pydantic import ValidationError

from app.core.messaging import Message, MessageRejected


async def on_order_issued(conn, msg: Message) -> None:
    try:
        data = OrderIssued.model_validate(msg.payload)   # pydantic-модель з contracts.md
    except ValidationError as exc:
        raise MessageRejected(str(exc))
    await conn.execute("UPDATE request SET ... WHERE id = $1", data.request_id)


HANDLERS = {"order.issued": on_order_issued}
```

**Повідомлення, відхилене остаточно** (`4xx` — помилка в обробнику чи
схемі), лежить в outbox відправника з `failed_at` і `last_error`. Після
виправлення його надсилають знову — у базі відправника:

```sql
UPDATE outbox SET failed_at = NULL, next_attempt_at = now()
 WHERE failed_at IS NOT NULL AND routing_key = 'slot.reserved';
```

**Міграція** — новий файл `migrations/NNN_опис.sql`. Застосований файл не
змінюють: нова зміна схеми — новий файл. Змінений застосований файл сервіс
помітить і не стартує (`MigrationChanged` у логах) — поверніть файл як був.

**Тести** — `make test s=<сервіс>`. Кожен тест отримує власну тимчасову
базу. Готові фікстури: `db_url`, `pool`, `migrated_pool` (з усіма
міграціями сервісу), `make_token(sub=..., role=...)` і
`test_key_source` — токен, який сервіс прийме. Як запустити сервіс у
тесті цілком — `tests/core/test_app.py`. Імена файлів у `tests/svc/` можуть
збігатися з `tests/core/` (pytest працює в режимі `importlib`).

**Старт і зупинка** — `build_app(on_startup=..., on_shutdown=...)`: async-функції,
що отримують `app`. `on_shutdown` виконується після зупинки доставки
outbox, поки пул бази ще відкритий.

**Не редагувати в сервісі** `app/core/`, `migrations/core/`, `tests/core/`,
`tests/conftest.py`, `Dockerfile`, `requirements-dev.txt`, `pytest.ini` —
їх генерує `make sync` з `templates/service/`. Потрібна зміна спільної
основи — правка в шаблоні й `make sync`; `make check` ловить розбіжність.

**Фронтенд** — сторінка своєї ролі (`frontend/<роль>.html`) і її скрипт
`frontend/js/pages/<роль>.js`. Запити — `RF.api("POST", "/api/requests/...", body)`
(токен, оновлення сесії й correlation ID — автоматично), помилка —
`RF.toast(RF.errorText(error))`. Вбудовані `<script>` заборонені політикою
CSP — лише файли в `js/`. Свій розділ на спільній сторінці — окремий
компонент у власному скрипті (див. [plan-pz3.md](plan-pz3.md), розділ 2а).

## 7. Погоджені рішення (2026-11-10)

1. Access — JWT RS256 на 15 хв; refresh — у cookie `HttpOnly` з ротацією й
   відкликанням усіх токенів при повторному використанні.
2. Ключ підпису генерується в базі Auth на першому старті, без файлів.
3. **Вхід через Google** (рішення команди): Google підтверджує особу, ролі
   й токени — наші. Клієнт — будь-хто з Google-акаунтом; майстер і
   диспетчер — лише за запрошенням диспетчера за email; перший диспетчер —
   з `.env`. Для тестів — `/dev/login`, вимкнений за замовчуванням і
   закритий шлюзом.
4. **Outbox з ПЗ3, а не з ПЗ4:** сервіси одразу пишуть повідомлення в
   outbox, а доставка на ПЗ3 іде HTTP-запитом. На ПЗ4 міняється лише
   доставка — на RabbitMQ; обробники й запис у outbox лишаються як є.
   Частина задачі ПЗ4 «transactional outbox» переходить у шаблон ПЗ3.
5. `/internal/messages` на ПЗ3 без автентифікації: його закриває шлюз, а
   всередині мережі Docker довіряємо сервісам. На ПЗ4 його замінює брокер
   з окремим користувачем на сервіс.
6. Фронтенд — статичні сторінки на Bootstrap 5 + Alpine.js без збірки,
   бібліотеки лежать у репозиторії.

## 8. ПЗ4: окрема пропозиція AMQP transport

Спільна зміна в `templates/service/app/core/amqp.py` згенерована у чотири
сервіси через `scripts/sync_template.py`. Бізнес-код інших учасників,
топологію, payload і версії залежностей не змінено. Зміна потребує
командного рев'ю перед публікацією.

`MESSAGING_TRANSPORT=http` — типово, зберігає ПЗ3. `amqp` потребує
`RABBITMQ_URL` з окремим користувачем сервісу. Переводити повний стенд
слід узгоджено: один сервіс у AMQP не підключає HTTP-сусідів до брокера.

Видавець використовує persistent messages, mandatory routing та publisher
confirms; outbox відмічається опублікованим лише після підтвердження.
Підтвердження брокера не означає завершення бізнес-обробки отримувачем.
Збій публікації лишає запис для існуючих повторів outbox (2..60 с).

Споживач пасивно перевіряє готові черги, не створює нових. QoS — 10.
Тіло AMQP містить лише payload. Метадані — message_id, correlation_id,
PascalCase type, app_id видавця, timestamp створення outbox та
headers.schema_version=1 — відповідають розділу 2 contracts.md.
Отримувач відновлює внутрішній конверт з цих властивостей та routing key.
Обробник і processed_message фіксуються разом; ACK —
після commit. Порушення формату — reject без requeue до існуючої DLQ.
Помилка обробника повторюється до трьох разів із паузами 1 і 2 с, потім DLQ.
Недоступна база — не помилка повідомлення: споживач чекає її з паузами 1, 2, 4 …
30 с без обмеження спроб і без ACK, тож перезапуск PostgreSQL не губить процеси.
Невідомий обробник також відхиляється, тому не слід вмикати AMQP у неповному
сервісі. Відновлення robust connection повертає споживача після збою брокера.

Зупинка скасовує підписки, чекає активні обробники до 15 с, припиняє relay
не довше ніж за 10 с (незавершений запис outbox лишається для повтору),
після цього закриває брокер і пул. Незавершена транзакція відкочується,
непідтверджене повідомлення повертає брокер. Liveness лишається незалежним
від залежностей; readiness враховує базу, broker connection і consumer channel.

Гарантія — щонайменше один раз з дедуплікацією, не exactly-once.
Існуючі класичні черги та стандартний DLX не дають абсолютної гарантії
збереження dead letters під час збою самого брокера. Quorum queues та
надійний повторний запуск DLQ потребують окремого рішення команди.

Семантика підтверджень: [RabbitMQ](https://www.rabbitmq.com/docs/confirms).
Інтерфейси клієнта: [aio-pika](https://docs.aio-pika.com/apidoc.html).
