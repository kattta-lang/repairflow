# Марії: сервіс «Ресурси» — з чого почати й що зробити

Цей файл — твоя інструкція на ПЗ3. Питання — до Катерини (тімлід).

## 1. Що вже є і що робиш ти

Готово й лежить у `main` (ПЗ2 і спільна основа ПЗ3):

- вся інфраструктура в Docker: бази, RabbitMQ, Redis, Prometheus, Grafana, шлюз;
- сервіс Auth: вхід через Google, ролі `client` / `master` / `dispatcher`;
- шаблон сервісу — у твоєму сервісі вже працюють перевірка токена й ролі,
  міграції, надсилання й прийом повідомлень, єдиний формат помилок, логи;
- каркас фронтенду: вхід, меню за роллю, `RF.api(...)` для запитів.

Тобі не треба писати нічого з цього. Твоя робота — **таблиці, ендпоінти,
обробники повідомлень, екрани й тести свого сервісу**.

План курсу: ПЗ3 — обов'язкові функції сервісу, ПЗ4 — необов'язкові функції
й обмін через RabbitMQ, ПЗ5 — k3s і захист. Зараз робимо ПЗ3. Перехід на
RabbitMQ на ПЗ4 зробить шаблон: твої обробники й `publish(...)` лишаться
як є, тож пиши одразу так, як описано нижче.

## 2. Що прочитати спершу (година)

1. [resources-service.md](resources-service.md) — **твій сервіс**: таблиці, правила, API. Це головний документ.
2. [contracts.md](contracts.md) — повідомлення між сервісами: розділи 2–5 (поля) і 7 (як вони ходять на ПЗ3).
3. [common-code.md](common-code.md), розділ 6 — як писати ендпоінт, обробник, міграцію, тест. Там готові приклади коду.
4. [plan-pz3.md](plan-pz3.md) — задачі всіх, залежності, п'ять сценаріїв приймання.

## 3. Запуск у себе

Потрібні Docker Desktop і git. Python локально не обов'язковий — тести
йдуть у контейнерах.

```
git clone <адреса репозиторію>
cd repairflow
copy .env.example .env
```

У `.env` заповни:

- `GOOGLE_CLIENT_ID` — дасть Катерина;
- `AUTH_BOOTSTRAP_DISPATCHER_EMAIL` — свій Gmail (станеш диспетчером у своїй локальній базі);
- `AUTH_DEV_LOGIN_ENABLED=true` — вхід для тестів без Google.

```
docker compose up -d --build
docker compose ps
```

Усі контейнери мають стати `healthy` (перший запуск — кілька хвилин).
http://localhost:8080 — вхід, http://localhost:8080/status.html — стан сервісів.

Часті команди:

| Що | Команда |
|---|---|
| Перезібрати свій сервіс після зміни коду | `docker compose up -d --build resources` |
| Логи свого сервісу | `docker compose logs -f resources` |
| Тести свого сервісу | `docker compose --profile test run --rm --build resources-test` |
| Почати з чистих баз | `docker compose down -v`, потім `up -d --build` |

**Токен без браузера** (щоб смикати ендпоінти з curl чи Postman).
Користувач має існувати: диспетчер — це твій Gmail, інших запроси на
сторінці диспетчера (адреси виду `client1@example.com` підходять).

```
docker compose exec auth python -c "import urllib.request,json;print(json.load(urllib.request.urlopen(urllib.request.Request('http://localhost:8000/dev/login',data=json.dumps({'email':'client1@example.com'}).encode(),headers={'content-type':'application/json'})))['access_token'])"
```

Далі: `curl -H "Authorization: Bearer <токен>" http://localhost:8080/api/resources/...`.
Токен живе 15 хвилин.

## 4. Де твій код

```
services/resources/
  app/main.py            підключити свої роутери й обробники (приклад у файлі)
  app/routes.py          ендпоінти
  app/handlers.py        обробники повідомлень
  app/...                решта твоїх модулів (логіку тримай окремо від ендпоінтів)
  migrations/001_….sql   твої таблиці
  tests/svc/             твої тести
scripts/seed.py                                         seed-дані
frontend/js/pages/dispatcher-resources.js               твої розділи на сторінці диспетчера
```

**Не редагуй** у сервісі `app/core/`, `migrations/core/`, `tests/core/`,
`tests/conftest.py`, `Dockerfile`, `pytest.ini`, `requirements-dev.txt` —
це копія шаблону, її перезаписує `scripts/sync_template.py`. Потрібна зміна
там або нова бібліотека — напиши Катерині.

Не чіпай чужі сервіси, `docker-compose.yml`, `frontend/js/api.js`,
`frontend/js/layout.js`. Сервіс не ходить у чужу базу й не імпортує чужий
код — лише повідомлення з контракту.

## 5. Задачі по порядку

| ID | Що зробити | Де описано | Гілка |
|---|---|---|---|
| M1 | Міграція: усі таблиці сервісу; перший рядок — `CREATE EXTENSION IF NOT EXISTS btree_gist;` | resources-service.md, розділ 1 | `mb/M1-migrations` |
| M2 | Довідник майстрів: `GET/POST /masters`, `PATCH /masters/{id}`, `PUT /masters/{id}/schedule`; **кожна** зміна майстра збільшує `version` і в тій самій транзакції робить `publish("master.updated")` з повним станом | розділи 4, 5; contracts.md 5.3 | `mb/M2-masters` |
| M7 | Чисті функції й unit-тести: вибір слота серед кандидатів; резерв матеріалів «усе або нічого» | розділи 2, 3 | `mb/M7-domain-tests` |
| M3 | Календар: обробники `reserve.slot` (перший придатний зі списку `candidates`) і `release.slot`; відповіді `slot.reserved` / `slot.reservation_failed` / `slot.released`; `GET /masters/{id}/calendar` | розділ 2; contracts.md 5.2, 5.3 | `mb/M3-calendar` |
| M4 | Склад: `GET/POST /materials`, прихід, `PUT /work-kits/{work_type}`; обробники `reserve.materials`, `release.materials`, списання за `request.closed` | розділ 3; contracts.md 5.2, 5.3 | `mb/M4-warehouse` |
| M5 | Seed-скрипт `scripts/seed.py`: через API запрошує майстрів в Auth, створює їх у Ресурсах із графіками, додає матеріали й комплекти на три типи робіт | plan-pz3.md, розділ 2 | `mb/M5-seed` |
| M6 | Екрани диспетчера: довідник майстрів і графік, склад | нижче | `mb/M6-screens` |

**Від кого залежиш.** Ні від кого. Команди Призначення (`reserve.*`,
`release.*`) перевіряй тестами — надсилай конверт на `/internal/messages`
свого застосунку в тесті (як у `tests/core/test_messaging.py`). Наживо вони
запрацюють, коли Катерина зіллє сагу.

**Хто залежить від тебе.** Призначення підбирає майстрів за подіями
`master.updated` — тому M1 і M2 потрібні першими, а M5 (seed) — одразу як
запрацюють M2 і склад: без майстрів у базі сагу не перевірити.

**Важливе про майстра.** `id` майстра в Ресурсах — це `id` користувача
Auth з роллю `master`. Порядок: диспетчер запрошує майстра в Auth
(`POST /api/auth/users`, у відповіді `id`) → з цим `id` створює майстра в
Ресурсах (`POST /masters`). Seed робить те саме через API; токен
диспетчера бере через `/dev/login` (він доступний лише зсередини мережі
Docker — за адресою `http://auth:8000/dev/login`; найпростіше запускати
seed у контейнері, обговори з Катериною, як саме).

**Бронювання без накладок** — обмеженням бази (`EXCLUDE USING gist`), а не
перевіркою в коді: два одночасні резерви на той самий час один із них
отримає помилку бази, її треба перетворити на `slot.reservation_failed`
або спробу наступного кандидата. Напиши на це тест.

**Екрани (M6).** На `frontend/dispatcher.html` твої розділи — «Майстри й
графіки» і «Склад»: заміни свої заглушки на `<section x-data="resourcesMasters">`
і `<section x-data="resourcesWarehouse">`, а логіку поклади в новий файл
`frontend/js/pages/dispatcher-resources.js` (`Alpine.data(...)`),
підключений у `<head>` після `layout.js` і перед `alpine.min.js`. Розділ
«Користувачі» на цій сторінці (і `js/pages/dispatcher.js`) — приклад форми,
таблиці й запитів; його не змінюй. Вбудовані `<script>` у HTML не працюють
(політика CSP) — лише файли в `js/`. Після зміни фронтенду:
`docker compose up -d --build frontend`.

**На ПЗ4 від тебе:** перевірка конкурентного бронювання під навантаженням
(розділ 6 твого документа). Зараз не роби.

## 6. Як здавати роботу (git)

- Кожна задача — окрема гілка від свіжого `main`: `mb/<ID>-<коротко>`,
  наприклад `mb/M2-masters`.
- Гілка `mb/M1-migrations`, у якій лежить цей файл, — твоя перша: роби в ній M1 (міграції).
- Готово → `git push` → pull request у `main` → рев'ю Катерини → злиття.
  Зливаємо **часто, малими шматками**: інші сервіси залежать від твого.
- Перед кожною новою гілкою: `git checkout main`, `git pull`.

```
git checkout mb/M1-migrations
...робота...
git add .
git commit -m "M1: міграції сервісу Ресурси"
git push
```

**Задача готова, коли:** є міграція; ендпоінти перевіряють роль;
повідомлення відповідають `contracts.md`; є тести на логіку; тести
проходять; після `docker compose down -v` і `up -d --build` сервіс `healthy`.

Застосовану міграцію не змінюй — сервіс це помітить і не стартує. Поки
міграція не злита в `main`, її можна правити, але тоді в себе —
`docker compose down -v`. Після злиття — лише новий файл `002_….sql`.

## 7. Якщо пишеш з ШІ-асистентом

Дай йому доступ до репозиторію (Claude Code, Cursor, Copilot — будь-що) і
почни з цього промпту. Для чату без доступу до файлів — додай до промпту
вміст трьох документів з розділу 2.

```
Ти допомагаєш мені реалізувати сервіс «Ресурси» у проєкті RepairFlow
(мікросервіси, Python 3.12, FastAPI, asyncpg, PostgreSQL, Docker Compose).

Спершу прочитай:
- docs/resources-service.md — що робить мій сервіс: таблиці, правила, API;
- docs/contracts.md — повідомлення між сервісами (поля — розділ 5);
- docs/common-code.md, розділ 6 — як тут пишуть ендпоінт, обробник
  повідомлення, міграцію й тест (є приклади);
- docs/guide-resources.md — мої задачі та межі.

Правила:
- Працюй лише в services/resources/app (крім app/core), services/resources/migrations
  (крім core), services/resources/tests/svc, scripts/seed.py,
  frontend/js/pages/dispatcher-resources.js.
  Файли app/core, tests/core, tests/conftest.py, Dockerfile, pytest.ini
  згенеровані — не змінюй їх. Нові бібліотеки не додавай.
- Ендпоінти: роль перевіряй через require_role / current_principal з
  app.core.security; помилки — raise ApiError(status, "code", "текст українською").
- Зміна стану й publish(conn, routing_key, payload) — в одній транзакції
  (async with transaction(pool) as conn). HTTP-виклики до інших сервісів
  не роби — лише publish; доставку виконує шаблон.
- Обробники повідомлень: async def handler(conn, msg: Message); реєструються
  в HANDLERS = {"routing.key": handler}. Payload перевіряй pydantic-моделлю
  за contracts.md; неприйнятне повідомлення — raise MessageRejected.
  Обробник має бути безпечним до повторів і запізнілих подій
  (правила — docs/contracts.md, розділ 3).
- Схема БД — точно як у docs/resources-service.md; SQL пиши руками (asyncpg, без ORM).
- Доменну логіку (вибір слота серед кандидатів, резерв матеріалів «усе або нічого») пиши чистими функціями окремо від
  ендпоінтів і покривай unit-тестами. Тести — pytest у services/resources/tests/svc,
  фікстури migrated_pool, make_token, test_key_source уже є в tests/conftest.py;
  приклад запуску застосунку в тесті — tests/core/test_app.py.
  Запуск: docker compose --profile test run --rm --build resources-test
- Ідентифікатори — англійською; коментарі, тексти помилок і документація —
  українською.
- Якщо документи суперечать одне одному або чогось бракує — не вигадуй,
  зупинись і скажи мені.

Зараз задача: M1 — міграція services/resources/migrations/001_resources.sql з усіма таблицями за
розділом 1 docs/resources-service.md (перший рядок — CREATE EXTENSION IF NOT EXISTS btree_gist).
Спочатку коротко опиши план і які файли створиш, потім пиши код.
```

Для кожної наступної задачі міняй останній абзац.

## 8. Якщо щось не так

- Сервіс не стартує — `docker compose logs resources`: остання помилка там.
- `401` на свій ендпоінт — токен прострочився (15 хв) або не той користувач.
- Повідомлення «не доходить» — у базі відправника таблиця `outbox`:
  `published_at` порожнє й `last_error` каже чому. Якщо отримувач ще не
  має обробника, повідомлення чекає й дійде само, коли обробник з'явиться.
- Усе, що стосується шаблону, Auth, шлюзу чи контракту, — до Катерини.
