# RepairFlow — Infrastructure Details

**Актуальна інтеграція ПЗ5:** повний стек працює в Docker Desktop Kubernetes
kind, namespace `repairflow-final`, а не в окремо встановленому k3s.
П’ять API по дві репліки, п’ять PostgreSQL 16, RabbitMQ, Redis, Celery worker/beat,
Frontend, Prometheus, Grafana і Tempo; 11 PVC. [Запуск і перевірки](final-demo.md).
Спільні probes/security/graceful shutdown успадковано від маніфестів Requests
через Kustomize replacements. Початкова таблиця нижче описує базу ПЗ3;
для ПЗ5 додано Celery 5.7.0, OpenTelemetry SDK/OTLP 1.45.2,
інструментацію 0.66b2 і Tempo 2.7.2. Панелі доступні через localhost port-forward.
Публічний Ingress/TLS і зовнішній OAuth не розгорнуто для локального стенда.

Детальна схема-план мікросервісної архітектури з урахуванням
інфраструктури. Стан: ПЗ3, етап 0 — інфраструктура задокеризована й
перевірена; сервіси побудовані на спільному шаблоні (docs/common-code.md),
Auth з входом через Google і каркас фронтенду готові.

![Схема інфраструктури](img/infrastructure.png)

## 1. Середовища

| Середовище | Чим розгортається | Коли |
|---|---|---|
| Локальна розробка | Docker Compose, один файл `docker-compose.yml` | ПЗ2–ПЗ4 |
| Демонстрація / кластер | Docker Desktop Kubernetes kind, Kustomize | ПЗ5 |

Обидва середовища використовують ті самі образи. Різняться лише способом
запуску та джерелом секретів: `.env` локально, Secrets у кластері.

## 2. Технологічний стек

Версії закріплені — і образів, і Python-залежностей, тому збірка
відтворювана. Нижче — фактичні версії, перевірені в запущених контейнерах.

| Компонент | Версія | Образ / пакет | Роль |
|---|---|---|---|
| Python | 3.12.16 | `python:3.12-slim` | Мова всіх сервісів |
| FastAPI | 0.162.3 | `fastapi` | HTTP API сервісів |
| Uvicorn | 0.54.0 | `uvicorn[standard]` | ASGI-сервер |
| asyncpg | 0.32.0 | `asyncpg` | Драйвер PostgreSQL, пул з'єднань |
| aio-pika | 9.6.2 | `aio-pika` | Клієнт RabbitMQ з автоматичним перепідключенням |
| prometheus-fastapi-instrumentator | 8.1.0 | | Метрики HTTP на `/metrics` (7.1.0 несумісна з FastAPI 0.162) |
| PyJWT[crypto] / httpx | 2.15.1 / 0.28.1 | | Токени RS256 і JWKS; HTTP між сервісами на ПЗ3 |
| pytest / pytest-asyncio | 9.2.0 / 1.4.1.post1 | лише стадія `test` образу | Тести в контейнерах |
| Bootstrap / Alpine.js | 5.3.3 / 3.14.1 | `frontend/vendor/` | Вигляд і шаблони сторінок без збірки |
| PostgreSQL | 16.15 | `postgres:16-alpine` | Власна БД кожного сервісу (4 контейнери) |
| RabbitMQ | 3.13.7 | `rabbitmq:3.13-management-alpine` | Брокер; плагіни `management`, `prometheus` |
| Redis | 7.4.7 | `redis:7-alpine` | Таймери сервісу Призначення (Celery, ПЗ4) |
| nginx | 1.27.5 | `nginx:1.27-alpine` | Фронтенд і API gateway |
| Prometheus | 3.0.1 | `prom/prometheus:v3.0.1` | Збір метрик |
| Grafana | 11.4.0 | `grafana/grafana:11.4.0` | Дашборд |
| Docker Engine / Compose | 28.5 / 2.40 | | Середовище розробки |

Заплановано: Celery (таймаут підтвердження наряду, ПЗ4), k3s (ПЗ5).
Наскрізне трасування на ПЗ2 забезпечує correlation ID; OpenTelemetry
додається на ПЗ5 разом із k3s.

## 3. Сервіси

| Сервіс | Каталог | Зона відповідальності | Власні дані | Відповідальний |
|---|---|---|---|---|
| Auth | `services/auth` | Автентифікація, ролі, видача JWT | Користувачі, ролі | спільна зона |
| Заявки | `services/requests` | Життєвий цикл заявки | Заявки, статуси, історія змін | Андрій |
| Ресурси | `services/resources` | Майстри, календарі, склад | Майстри, броні вікон, залишки, резерви | Марія |
| Призначення | `services/assignment` | Підбір виконавця, оркестрація саги | Наряди, стан саги, черга нерозібраних | Катерина |
| Фронтенд | `frontend` | Інтерфейс і єдина точка входу | — | спільна зона |

Усі чотири сервіси зібрані за одним шаблоном Dockerfile і відрізняються
лише вмістом `app/` та змінними оточення. Шаблон не зв'язує сервіси:
кожен має власний Dockerfile і може змінити технологію незалежно.

## 4. Контейнери

| Контейнер | Образ | Призначення | Порт у мережі | Порт назовні | Том | Healthcheck |
|---|---|---|---|---|---|---|
| `rf-frontend` | збирається з `frontend/` | Фронтенд, API gateway | 80 | **8080** | — | `GET /` |
| `rf-auth` | `services/auth` | Auth | 8000 | — | — | `GET /health` |
| `rf-requests` | `services/requests` | Заявки | 8000 | — | — | `GET /health` |
| `rf-resources` | `services/resources` | Ресурси | 8000 | — | — | `GET /health` |
| `rf-assignment` | `services/assignment` | Призначення | 8000 | — | — | `GET /health` |
| `rf-auth-db` | `postgres:16-alpine` | БД `auth` | 5432 | — | `auth-db-data` | `pg_isready` |
| `rf-requests-db` | `postgres:16-alpine` | БД `requests` | 5432 | — | `requests-db-data` | `pg_isready` |
| `rf-resources-db` | `postgres:16-alpine` | БД `resources` | 5432 | — | `resources-db-data` | `pg_isready` |
| `rf-assignment-db` | `postgres:16-alpine` | БД `assignment` | 5432 | — | `assignment-db-data` | `pg_isready` |
| `rf-rabbitmq` | `rabbitmq:3.13-management-alpine` | Брокер | 5672, 15672, 15692 | **127.0.0.1:15672** | `rabbitmq-data` | `rabbitmq-diagnostics check_running` |
| `rf-rabbitmq-init` | `python:3.12-slim` | Одноразово: топологія й користувачі брокера | — | — | — | завершується з кодом 0 |
| `rf-redis` | `redis:7-alpine` | Таймери Призначення | 6379 | — | `redis-data` | `redis-cli ping` з паролем |
| `rf-prometheus` | `prom/prometheus:v3.0.1` | Збір метрик | 9090 | — | `prometheus-data` | `GET /-/ready` |
| `rf-grafana` | `grafana/grafana:11.4.0` | Дашборд | 3000 | **127.0.0.1:3000** | `grafana-data` | `GET /api/health` |

Процеси сервісів працюють від окремого користувача `appuser` (uid 10001),
а не від root.

## 5. Мережа і доступ ззовні

Усі контейнери в одній bridge-мережі `repairflow` і знаходять один одного
за іменами (вбудований DNS Docker). Назовні опубліковано три порти:

| Порт | Що | Кому доступний |
|---|---|---|
| 8080 | Фронтенд і API | Усім, хто бачить машину (у т. ч. телефон майстра в локальній мережі) |
| 127.0.0.1:3000 | Grafana | Лише з машини розробника |
| 127.0.0.1:15672 | Панель RabbitMQ | Лише з машини розробника |

Бази даних, сервіси, Redis і Prometheus портів не публікують.

### API gateway (nginx)

| Запит | Куди | Примітка |
|---|---|---|
| `/` | статичний `index.html` | Фронтенд |
| `/api/auth/…` | `auth:8000/…` | Префікс знімається |
| `/api/requests/…` | `requests:8000/…` | |
| `/api/resources/…` | `resources:8000/…` | |
| `/api/assignment/…` | `assignment:8000/…` | |
| `/api/<сервіс>/metrics`, `/docs`, `/redoc`, `/openapi.json`, `/internal/…` | `404` | Службові ендпоінти — лише всередині мережі |
| `/api/<невідомий>/…` | `404 {"error":"unknown_service"}` | |
| сервіс не відповідає | `503 {"error":"service_unavailable","service":…}` | Лише на префіксі цього сервісу |

Імена сервісів nginx резолвить під час запиту (`resolver 127.0.0.11`), а
не один раз при старті. Тому шлюз стартує незалежно від сервісів, а
падіння одного сервісу не зачіпає решту інтерфейсу.

### Correlation ID

Шлюз приймає `X-Correlation-Id` від клієнта лише тоді, коли це UUID
малими літерами (з дефісами чи без); інакше генерує власний із
`$request_id`. В обох випадках ідентифікатор приводиться до канонічного
вигляду `8-4-4-4-12` — того самого, що в сервісах. Ідентифікатор передається сервісу,
повертається клієнту в заголовку відповіді й записується в журнал шлюзу.
Сервіси копіюють його у властивість `correlation_id` кожного повідомлення,
тому весь шлях заявки знаходиться за одним ідентифікатором.

## 6. Модель взаємодії

| Канал | Протокол | Де використовується |
|---|---|---|
| Браузер → шлюз → сервіс | HTTP, JSON | Усі дії користувачів |
| Сервіс → сервіс | AMQP через RabbitMQ: події та команди | Увесь процес видачі наряду |
| Сервіс → своя БД | PostgreSQL | Лише власна база |
| Призначення → Redis | Redis з паролем | Таймери підтвердження наряду (ПЗ4) |
| Prometheus → сервіси, брокер | HTTP pull `/metrics` | Метрики |

Бізнес-процеси між сервісами йдуть лише через брокер. Синхронних викликів два,
обидва — читання: ключі підпису Auth (JWKS) і перевірка власника заявки, яку
Сповіщення роблять через API Заявок з токеном самого клієнта. За
планом спринтів на ПЗ3 сервіси тимчасово взаємодіють напряму, на ПЗ4
взаємодія переводиться на брокер. Щоб перехід не зачепив логіку, на ПЗ3
сервіси надсилають ті самі повідомлення з контракту HTTP-запитом на
внутрішній ендпоінт отримувача `POST /internal/messages` (див.
[contracts.md](contracts.md), розділ 7). Шлюз цей ендпоінт назовні не
пропускає.

### Автентифікація між сервісами

Рішення, що реалізується на ПЗ3: Auth підписує JWT асиметричним ключем
(RS256). Приватний ключ є лише в Auth. Публічний ключ решта сервісів
отримують із внутрішнього ендпоінта `http://auth:8000/.well-known/jwks.json`
і перевіряють токен самостійно, без запиту до Auth на кожну дію. Роль
(`client`, `master`, `dispatcher`) і ідентифікатор користувача беруться з
токена; право на конкретну операцію перевіряє сервіс-власник даних.

## 7. Брокер повідомлень

![Топологія RabbitMQ](img/rabbitmq-topology.png)

Топологію створює одноразовий контейнер `rabbitmq-init` через management
API до старту сервісів. Сервіси не оголошують черги самі й не мають на
це права, тому топологія — єдине джерело правди для контракту
([contracts.md](contracts.md)). Усі операції скрипта ідемпотентні:
повторний запуск нічого не дублює.

### Exchanges

| Exchange | Тип | Призначення |
|---|---|---|
| `repairflow.events` | topic | Події — факти, що вже сталися |
| `repairflow.commands` | direct | Команди — адресні вказівки одному виконавцю |
| `repairflow.dlx` | topic | Dead letter exchange |

### Черги

| Черга | Споживач | Прив'язки | DLQ |
|---|---|---|---|
| `assignment.events` | Призначення | `request.created`, `request.cancelled`, `slot.reserved`, `slot.reservation_failed`, `slot.released`, `materials.reserved`, `materials.reservation_failed`, `materials.released`, `master.updated` | `assignment.events.dead` |
| `requests.events` | Заявки | `order.issued`, `assignment.accepted`, `assignment.rejected`, `assignment.expired`, `assignment.failed` | `requests.events.dead` |
| `resources.commands` | Ресурси | `reserve.slot`, `reserve.materials`, `release.slot`, `release.materials` | `resources.commands.dead` |
| `resources.events` | Ресурси | `request.closed` — списання матеріалів після закриття роботи | `resources.events.dead` |

Усі черги durable. Кожна має `x-dead-letter-exchange = repairflow.dlx` і
власний routing key `<черга>.dead`: повідомлення, відхилене без
повернення, потрапляє у свою мертву чергу із заголовком `x-death`
(причина, вихідна черга, час).

Повтори (ПЗ4) виконує сам споживач, окремих черг затримки немає:
помилка обробника — до трьох спроб із паузами 1 і 2 с, потім DLQ;
недоступна база — очікування з паузами до 30 с, повідомлення лишається
непідтвердженим. Невалідне повідомлення йде в DLQ одразу.

### Користувачі й права

| Користувач | configure | write (публікація в) | read (читання з) |
|---|---|---|---|
| `repairflow` (адмін) | усе | усе | усе — лише `rabbitmq-init` і людина в панелі |
| `auth` | — | `repairflow.events` | — |
| `requests` | — | `repairflow.events` | `requests.events` |
| `resources` | — | `repairflow.events` | `resources.commands`, `resources.events` |
| `assignment` | — | `repairflow.events`, `repairflow.commands` | `assignment.events` |

Команди може надсилати лише Призначення — оркестратор саги. Жоден сервіс
не може прочитати чужу чергу, оголосити нову чи видалити наявну.
Користувачі сервісів не мають тегів, тож не мають доступу до панелі.

## 8. Бази даних

Чотири окремі контейнери PostgreSQL, по одному на сервіс, кожен з
окремими обліковими даними. Сервіс знає пароль лише до своєї бази.

| Контейнер | БД | Користувач | Власник | Таблиці на ПЗ2 |
|---|---|---|---|---|
| `rf-auth-db` | `auth` | `auth_svc` | Auth | `outbox`, `processed_message` |
| `rf-requests-db` | `requests` | `requests_svc` | Заявки | `outbox`, `processed_message` |
| `rf-resources-db` | `resources` | `resources_svc` | Ресурси | `outbox`, `processed_message` |
| `rf-assignment-db` | `assignment` | `assignment_svc` | Призначення | `outbox`, `processed_message` |

Правила:

- зовнішніх ключів між базами немає, спільні моделі не імпортуються;
- зв'язок між даними різних сервісів — лише за ідентифікаторами (UUID);
- поля для відображення копіюються в момент події: власником даних
  лишається один сервіс, споживач тримає копію лише потрібних полів.

Інфраструктурні таблиці однакові за структурою, але в кожній базі свої:

- **`outbox`** — `message_id`, `correlation_id`, `exchange`, `routing_key`,
  `payload`, `created_at`, `published_at`. Подія пишеться сюди тією ж
  транзакцією, що й зміна стану; публікатор відправляє рядки з
  `published_at IS NULL` (частковий індекс). Без цього можливий стан, коли
  дані змінено, а події немає.
- **`processed_message`** — `message_id`, `processed_at`. Ідентифікатори
  оброблених повідомлень для відкидання дублікатів.

Таблиці створюють міграції, які кожен сервіс застосовує на старті:
`migrations/core/*.sql` — спільні з шаблону (outbox, processed_message,
стан доставки), `migrations/*.sql` — власні таблиці сервісу. Застосовані
записуються в `schema_migrations`; змінена схема — завжди новий файл.
(На ПЗ2 ці таблиці створював `db/init`; каталог прибрано.)

## 9. Конфігурація і секрети

Секрети не зберігаються в коді й образах: усе передається змінними
оточення з файлу `.env`, який не комітиться. Шаблон — `.env.example`.
У k3s ті самі змінні приходять із Secrets.

| Змінна | Хто отримує |
|---|---|
| `<SERVICE>_DB_USER`, `<SERVICE>_DB_PASSWORD` | Контейнер БД і лише свій сервіс (у складі `DATABASE_URL`) |
| `RABBITMQ_ADMIN_USER`, `RABBITMQ_ADMIN_PASSWORD` | Брокер і `rabbitmq-init` |
| `RABBITMQ_<SERVICE>_PASSWORD` | `rabbitmq-init` і лише свій сервіс (у складі `RABBITMQ_URL`) |
| `REDIS_PASSWORD` | Redis і лише Призначення (у складі `REDIS_URL`) |
| `GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD` | Grafana |
| `FRONTEND_PORT`, `GRAFANA_PORT`, `RABBITMQ_UI_PORT` | Публікація портів |
| `GOOGLE_CLIENT_ID` | Auth: Client ID для входу через Google (не секрет) |
| `AUTH_BOOTSTRAP_DISPATCHER_EMAIL` | Auth: Gmail першого диспетчера |
| `AUTH_DEV_LOGIN_ENABLED` | Auth: вхід без Google для тестів — лише локально, шлюз його не пропускає |
| `AUTH_COOKIE_SECURE` | Auth: cookie refresh-токена лише через HTTPS (`localhost` браузери вважають безпечним) |
| `AUTH_JWKS_URL` | Усі сервіси: звідки брати публічні ключі Auth (у compose задано) |

Вхід через Google на ПЗ5 у k3s потребуватиме HTTPS: Google приймає
JavaScript origins лише з `https://` або `http://localhost`.

Параметри поведінки сервісу Призначення: `ASSIGNMENT_CONFIRM_TIMEOUT_SECONDS`
(900 — час на підтвердження наряду), `ASSIGNMENT_MAX_ATTEMPTS` (3 —
спроби підбору до передачі диспетчеру).

## 10. Порядок запуску

![Порядок запуску](img/startup-order.png)

Порядок керується healthcheck'ами, а не затримками:

1. Бази, брокер, Redis і Prometheus стартують паралельно.
2. `rabbitmq-init` чекає, поки брокер стане `healthy`, створює топологію
   й користувачів і завершується з кодом 0.
3. Кожен сервіс стартує лише тоді, коли його база `healthy`, брокер
   `healthy`, а `rabbitmq-init` завершився успішно. Призначення
   додатково чекає на Redis.
4. Grafana чекає на Prometheus.

Якщо `rabbitmq-init` завершився з помилкою, жоден сервіс не стартує —
краще не запуститися, ніж працювати з неповною топологією.

### Health і readiness

| Ендпоінт | Що означає | Хто використовує |
|---|---|---|
| `/health` | Liveness: процес живий | Healthcheck Docker; liveness probe у k3s |
| `/ready` | Readiness: БД і брокер доступні, `503` — якщо ні | Фронтенд; readiness probe у k3s |
| `/metrics` | Метрики Prometheus | Prometheus |

Сервіс може бути живим, але не готовим — наприклад, поки чекає на базу
після її перезапуску. Тоді його не треба перезапускати, але й трафік на
нього не йде.

## 11. Моніторинг

Prometheus сам опитує цілі (pull-модель) кожні 15 с, дані зберігаються
7 днів. Порт Prometheus назовні не опублікований — дані показує Grafana.

| Job | Ціль | Що збирається |
|---|---|---|
| `repairflow-services` | `auth`, `requests`, `resources`, `assignment` :8000/metrics | `up`, HTTP-запити, затримки, пам'ять процесів |
| `rabbitmq` | `rabbitmq:15692/metrics` | Агреговані метрики вузла |
| `rabbitmq-queues` | `rabbitmq:15692/metrics/detailed` | Глибина кожної черги, споживачі, DLQ |
| `prometheus` | `localhost:9090` | Сам Prometheus |

Джерело даних і дашборд підключаються автоматично (provisioning), тож
Grafana готова одразу після `docker compose up`. Дашборд
«RepairFlow · стан системи» відкривається як домашній:

| Панель | Що показує |
|---|---|
| Стан сервісів | UP/DOWN кожного сервісу |
| Брокер і моніторинг | UP/DOWN RabbitMQ і Prometheus |
| Повідомлення в DLQ | Сума по всіх мертвих чергах; > 0 — червоне |
| HTTP-запити за секунду | Навантаження за сервісами |
| Затримка відповіді, p95 | За сервісами |
| Відповіді 5xx за секунду | Помилки сервісів |
| Пам'ять процесів | За сервісами |
| Глибина черг | Скільки повідомлень чекає на обробку |
| Споживачі черг | 0 — повідомлення накопичуються без обробки |
| Повідомлення в DLQ за чергами | Яка саме черга не справляється |

На ПЗ4 додаються метрики саги: наряди за станами, компенсації за
причинами, час від заявки до наряду, частка невдалих резервувань, частка
заявок у диспетчера, таймаути підтвердження.

## 12. Структура репозиторію

```
docker-compose.yml        уся інфраструктура локальної розробки (+ профіль test)
.env.example              шаблон змінних оточення
Makefile                  часті команди
templates/service/        шаблон сервісу — канонічна копія спільної основи
scripts/                  sync_template.py, check_frontend.mjs
services/<сервіс>/
    Dockerfile            згенеровано з шаблону: стадії base, test, runtime
    requirements.txt      точні версії залежностей
    app/core/             згенеровано з шаблону — не редагувати
    app/main.py           build_app(...) з роутерами й обробниками сервісу
    migrations/           core/ з шаблону + власні міграції сервісу
    tests/                core/ з шаблону + svc/ власні тести сервісу
frontend/
    nginx.conf, proxy-common.inc       шлюз
    *.html, js/, css/, vendor/         сторінки на Bootstrap і Alpine.js
tests/e2e/                наскрізні тести проти запущеного стеку
infra/rabbitmq/           init_topology.py, enabled_plugins
infra/prometheus/         prometheus.yml
infra/grafana/            provisioning: джерело даних, дашборд
docs/                     цей документ, контракт, документи сервісів, план ПЗ3
```

## 13. Середовище розробника

1. Встановити Docker Desktop і Git.
2. Склонувати репозиторій.
3. `cp .env.example .env`, змінити паролі; вписати `GOOGLE_CLIENT_ID` і
   свій Gmail в `AUTH_BOOTSTRAP_DISPATCHER_EMAIL` (до першого старту —
   інакше `make clean`).
4. `docker compose up -d --build` (або `make up`).
5. Перевірити: `docker compose ps` — усі контейнери `healthy`,
   `rf-rabbitmq-init` — `Exited (0)`; http://localhost:8080/status.html
   показує «готовий» для чотирьох сервісів; http://localhost:8080 —
   вхід через Google.

| Команда | Що робить |
|---|---|
| `make up` | Зібрати й підняти |
| `make ps` | Стан контейнерів |
| `make logs` | Логи всіх контейнерів |
| `make restart` | Перезапустити лише прикладні сервіси |
| `make down` | Зупинити |
| `make clean` | Зупинити й видалити дані (томи) |
| `make sync` | Скопіювати шаблон у всі сервіси (`python scripts/sync_template.py`) |
| `make check` | Перевірити, що шаблон скрізь однаковий (`… --check`) |
| `make test s=<сервіс>` | Тести сервісу (`docker compose --profile test run --rm --build <сервіс>-test`) |
| `make e2e` | Наскрізні тести проти запущеного стеку (`docker compose --profile test run --rm --build e2e`) |
| `node scripts/check_frontend.mjs` | Перевірка сторінок у headless Chrome |

Без `make` — команди в дужках напряму.

Типові ситуації:

- **Змінено паролі БД чи першого диспетчера, а ефекту немає** — вони
  застосовуються лише при першій ініціалізації тому: `make clean`, потім `make up`.
- **Змінено файл у `app/core` сервісу, а `make check` скаржиться** — спільну
  основу змінюють лише в `templates/service/`, потім `make sync`.
- **Сервіс у стані `Created` і не стартує** — `docker compose logs rabbitmq-init`:
  сервіси чекають на успішне створення топології.
- **Порт зайнятий** — змінити `FRONTEND_PORT` / `GRAFANA_PORT` / `RABBITMQ_UI_PORT` у `.env`.

## 14. Перевірка

Що перевірено на запущеному стеку (`docker compose up` з нуля):

| Перевірка | Результат |
|---|---|
| Усі 13 довготривалих контейнерів | `healthy`; `rabbitmq-init` — `Exited (0)` |
| `/ready` усіх сервісів через шлюз | `200`, `database: true`, `broker: true` |
| Повторний запуск `rabbitmq-init` | Кількість прив'язок не змінилася (31) |
| Подія `order.issued` у `repairflow.events` | Потрапила в `requests.events` |
| Подія `request.closed` у `repairflow.events` | Потрапила в `resources.events`; користувач `resources` її прочитав |
| Користувач `resources` читає `requests.events` | Відмова: `ACCESS_REFUSED` |
| Повідомлення, відхилене без повернення | Потрапило у `*.dead` із заголовком `x-death` |
| Сервіс Заявки підключається до БД Ресурсів | Відмова: `password authentication failed` |
| Користувач `requests` публікує в `repairflow.commands` | Відмова: `ACCESS_REFUSED` |
| Користувач `requests` читає `assignment.events` | Відмова: `ACCESS_REFUSED` |
| Користувач `requests` оголошує нову чергу | Відмова: `ACCESS_REFUSED` |
| Користувач `assignment` надсилає команду | Дозволено |
| Redis без пароля | `NOAUTH Authentication required` |
| `/api/auth/metrics`, `/docs`, `/openapi.json` ззовні | `404` |
| Запит без `X-Correlation-Id` / зі сміттям у заголовку | Шлюз генерує власний ідентифікатор |
| Запит із UUID у `X-Correlation-Id` | Ідентифікатор клієнта зберігається |
| Зупинено сервіс Ресурси | `/api/resources/` → `503`, решта сервісів — `200` |
| Ресурси знову запущено | `/api/resources/ready` → `200` без перезапуску шлюзу |
| Цілі Prometheus | Усі 7 — `up` |
| Запити дашборда Grafana | Усі 10 повертають дані |
