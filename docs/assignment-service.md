# Сервіс «Призначення» — схема БД і модель стану саги

Відповідальна: Катерина. Задачі спринту 2 (ПЗ2) за звітом ПЗ1: схема БД,
модель стану саги, узгодження контрактів подій і команд
([contracts.md](contracts.md)), схема розгортання
([infrastructure.md](infrastructure.md)).

Сервіс володіє рішенням про призначення та станом процесу його виконання.
Заявками володіє сервіс Заявки, майстрами й складом — Ресурси.

## 1. Схема бази даних `assignment`

![Схема БД сервісу Призначення](img/assignment-db.png)

Зовнішні ключі є лише всередині цієї бази. `request_id` і `master_id` —
ідентифікатори з чужих сервісів без зовнішніх ключів.

### `assignment` — наряд і поточний стан саги

Один рядок на заявку; змінюється лише в межах транзакції з рядковим
блокуванням (`SELECT … FOR UPDATE`), бо обробник подій, HTTP-запит
майстра й таймер можуть звернутися до того самого наряду одночасно.

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `id` | UUID | PK | `assignment_id` у повідомленнях |
| `request_id` | UUID | NOT NULL, UNIQUE | Одна сага на заявку |
| `correlation_id` | UUID | NOT NULL | З `request.created`, копіюється в усі повідомлення процесу |
| `work_type` | TEXT | NOT NULL, CHECK | Копія з `request.created` — для підбору |
| `urgency` | TEXT | NOT NULL, CHECK | Для пріоритету в черзі диспетчера |
| `district` | TEXT | NOT NULL | Для підбору |
| `address`, `description` | TEXT | NOT NULL | Для наряду майстра |
| `preferred_from`, `preferred_to` | TIMESTAMPTZ | NOT NULL | Бажане вікно клієнта |
| `state` | TEXT | NOT NULL, CHECK | Стан саги (розділ 2) |
| `attempt` | INT | NOT NULL, ≥ 0 | Номер поточної спроби підбору |
| `max_attempts` | INT | NOT NULL | Фіксується при створенні з `ASSIGNMENT_MAX_ATTEMPTS` |
| `master_id` | UUID | NULL | Кандидат поточної спроби |
| `slot_state` | TEXT | NOT NULL, CHECK | `none` · `requested` · `reserved` · `releasing` · `released` |
| `slot_id` | UUID | NULL | З `slot.reserved` |
| `slot_from`, `slot_to` | TIMESTAMPTZ | NULL | Фактично заброньований час |
| `materials_state` | TEXT | NOT NULL, CHECK | Ті самі значення, що й `slot_state` |
| `materials_reservation_id` | UUID | NULL | З `materials.reserved` |
| `after_compensation` | TEXT | NULL, CHECK | Куди перейти після звільнення: `retry` · `fail` · `cancel` · `reassign` |
| `reassign_to` | UUID | NULL | Майстер, якому диспетчер перепризначає наряд (ПЗ4) |
| `failure_reason` | TEXT | NULL | `no_candidates` · `no_free_slot` · `attempts_exhausted` · `insufficient_stock` · `unknown_material` |
| `assigned_by` | UUID | NULL | Диспетчер, якщо майстра призначено вручну |
| `confirm_deadline` | TIMESTAMPTZ | NULL | Крайній час підтвердження наряду |
| `created_at`, `updated_at` | TIMESTAMPTZ | NOT NULL | |

Індекси: `(state)`; `(master_id) WHERE state IN ('ISSUED','ACCEPTED')` —
для підрахунку завантаження майстра.

Окремі стани ресурсів (`slot_state`, `materials_state`) потрібні для
компенсації: сага знає не лише, що підтверджено, а й що вже запитано.
Якщо заявку скасовано, поки відповідь на `reserve.slot` ще в дорозі,
звільнення все одно надсилається — інакше запізнілий резерв залишився б
висіти.

### `saga_step` — журнал кроків саги

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `id` | BIGSERIAL | PK | |
| `assignment_id` | UUID | FK → `assignment`, NOT NULL | |
| `attempt` | INT | NOT NULL | |
| `step` | TEXT | NOT NULL | `reserve_slot`, `reserve_materials`, `issue`, `accept`, `reject`, `expire`, `release_slot`, `release_materials`, `fail`, `cancel`, `manual_assign` |
| `outcome` | TEXT | NOT NULL | `sent` · `succeeded` · `failed` · `ignored` (запізніла чи повторна подія) |
| `message_id` | UUID | NULL | Команда чи подія, що спричинила крок |
| `detail` | JSONB | NULL | Причина, кандидат тощо |
| `created_at` | TIMESTAMPTZ | NOT NULL | |

Лише додавання, без змін. Разом із `correlation_id` дає повну історію:
що, коли й чому сталося з нарядом.

### `master_projection` — копія довідника майстрів

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `master_id` | UUID | PK | |
| `version` | BIGINT | NOT NULL | З `master.updated`; старіша версія ігнорується |
| `full_name`, `phone` | TEXT | NOT NULL | Для `order.issued` |
| `specializations` | TEXT[] | NOT NULL | Індекс GIN |
| `districts` | TEXT[] | NOT NULL | Індекс GIN |
| `active` | BOOLEAN | NOT NULL | `false` — не кандидат |
| `updated_at` | TIMESTAMPTZ | NOT NULL | |

Жива копія, а не знімок: оновлюється кожною подією `master.updated`.
Завантаження майстра не зберігається лічильником, а рахується з
`assignment` — лічильник міг би розійтися з фактичним станом.

### `rejected_candidate` — кого не пропонувати повторно

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `assignment_id` | UUID | FK → `assignment`, PK (разом із `master_id`) | |
| `master_id` | UUID | PK | |
| `reason` | TEXT | NOT NULL | `rejected` · `expired` · `reassigned` |
| `created_at` | TIMESTAMPTZ | NOT NULL | |

### `queue_item` — черга нерозібраних заявок диспетчера

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `assignment_id` | UUID | PK, FK → `assignment` | |
| `priority` | INT | NOT NULL | `urgent` — вище |
| `reason` | TEXT | NOT NULL | Як `failure_reason` |
| `enqueued_at` | TIMESTAMPTZ | NOT NULL | |
| `resolved_at` | TIMESTAMPTZ | NULL | Коли диспетчер призначив майстра |

Індекс: `(priority DESC, enqueued_at) WHERE resolved_at IS NULL`.

### `scheduled_timeout` — заплановані таймаути підтвердження

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `id` | UUID | PK | Ідентифікатор задачі Celery |
| `assignment_id` | UUID | FK → `assignment`, NOT NULL | |
| `attempt` | INT | NOT NULL | Таймаут чужої спроби ігнорується |
| `fire_at` | TIMESTAMPTZ | NOT NULL | |
| `status` | TEXT | NOT NULL, CHECK | `pending` · `fired` · `cancelled` |

Індекс: `(fire_at) WHERE status = 'pending'`.

Таблиця — джерело правди для таймерів, Redis лише будить сервіс у
потрібний момент. Задача Celery перевіряє рядок і `attempt`: якщо наряд
уже підтверджено чи почалася інша спроба, таймер нічого не робить. Якщо
Redis втратив задачу, періодична перевірка знайде прострочені `pending`.

### `cancelled_request` — скасування, що випередило створення

`request_id` PK, `cancelled_at`. Порядок подій не гарантовано: якщо
`request.cancelled` прийшло раніше за `request.created`, наряду ще немає.
Запис тут не дає сазі початися, коли `request.created` таки дійде.
Перед перевіркою обидва обробники беруть транзакційне advisory-блокування
за `request_id`. Воно діє навіть тоді, коли рядка наряду ще немає.

### `outbox`, `processed_message`

Однакові для всіх сервісів, описані в [infrastructure.md](infrastructure.md),
розділ 8.

## 2. Машина станів саги

![Машина станів саги](img/saga-states.png)

| Стан | Що відбувається | Термінальний |
|---|---|---|
| `PENDING` | Кандидатів відібрано, надіслано `reserve.slot` зі списком | |
| `SLOT_RESERVED` | Час майстра заброньовано, надіслано `reserve.materials` | |
| `ISSUED` | Матеріали зарезервовано, наряд видано, йде таймер підтвердження | |
| `ACCEPTED` | Майстер прийняв наряд, робота триває | |
| `CLOSED` | Роботу завершено (`request.closed`) | так |
| `COMPENSATING` | Надіслано звільнення, чекаємо на `*.released` | |
| `FAILED` | Автоматичний підбір неможливий, заявка в черзі диспетчера | так, доки диспетчер не призначить вручну |
| `CANCELLED` | Заявку скасовано, ресурси звільнено | так |

Стан `MATERIALS_RESERVED` зі схеми ПЗ1 не зберігається окремо: отримавши
`materials.reserved`, сервіс у тій самій транзакції видає наряд і
публікує `order.issued`, тож проміжного стану, який хтось міг би
спостерігати, немає.

### Переходи

| Подія | Зі стану | У стан | Дії (одна транзакція) |
|---|---|---|---|
| `request.created` | — | `PENDING` або `FAILED` | Створити наряд, `attempt = 1`, відібрати кандидатів, `reserve.slot` зі списком. Кандидатів немає → `FAILED`, `queue_item`, `assignment.failed` |
| `slot.reserved` | `PENDING` | `SLOT_RESERVED` | Зберегти обраного майстра й слот, `reserve.materials` |
| `slot.reservation_failed` | `PENDING` | `FAILED` | Жоден кандидат не має вільного часу у вікні: `queue_item`, `assignment.failed` (`no_free_slot`) |
| `materials.reserved` | `SLOT_RESERVED` | `ISSUED` | Запланувати таймаут, `order.issued` |
| `materials.reservation_failed` | `SLOT_RESERVED` | `COMPENSATING` | `after_compensation = fail`, `release.slot`; причину з події передати в `assignment.failed` |
| майстер прийняв (HTTP) | `ISSUED` | `ACCEPTED` | Перевірити, що наряд виданий цьому майстру; скасувати таймаут; `assignment.accepted` |
| майстер відмовився (HTTP) | `ISSUED` | `COMPENSATING` | `after_compensation = retry`, кандидата в `rejected_candidate`, `release.slot` + `release.materials`, `assignment.rejected` |
| таймаут підтвердження | `ISSUED` | `COMPENSATING` | Те саме, що відмова, але `assignment.expired` |
| диспетчер перепризначив (HTTP, ПЗ4) | `ISSUED` | `COMPENSATING` | `after_compensation = reassign`, `reassign_to`; звільнити обидва резерви; `assignment.rejected` (`reason = reassigned`) |
| `request.closed` | `ACCEPTED` | `CLOSED` | Наряд зникає зі списку майстра й не рахується в завантаженні |
| `request.cancelled` | будь-який нетермінальний або `ACCEPTED` | `COMPENSATING` | `after_compensation = cancel`; звільнити все, що в стані `requested` чи `reserved` |
| `slot.released` / `materials.released` | `COMPENSATING` | `COMPENSATING` або далі | Позначити ресурс `released`. Коли нічого не лишилося: `retry` → `PENDING` з наступним кандидатом; `fail` → `FAILED` + `assignment.failed`; `cancel` → `CANCELLED`; `reassign` → `PENDING` з `reassign_to` як єдиним кандидатом |
| диспетчер призначив вручну (HTTP) | `FAILED` | `PENDING` | `attempt + 1`, `assigned_by`; `reserve.slot` з одним кандидатом — обраним майстром, далі звичайна сага |

Події, що не відповідають поточному стану чи мають іншу `attempt`,
записуються в `saga_step` і більше нічого не змінюють: це запізнілі або
повторні повідомлення, а не помилки.

## 3. Підбір виконавця

1. Кандидати — з `master_projection`: `active`, `work_type` ∈
   `specializations`, `district` ∈ `districts`, не в `rejected_candidate`
   для цього наряду.
2. Порядок — за завантаженням: менше нарядів у `ISSUED` / `ACCEPTED`,
   час яких ще не минув, — вище.
3. До 10 перших кандидатів ідуть в одній команді `reserve.slot`. Ресурси
   бронюють найраніше вільне вікно серед них, а при однаковому часі — у
   кандидата, що стоїть у списку раніше. Це правило з ПЗ1: «найближче
   вікно, при рівних умовах менше завантаження». Завантаження знає
   Призначення, календарі — лише Ресурси, тож правило розподілено між
   сервісами без синхронних запитів.
4. Жоден кандидат не має вільного часу у вікні — `slot.reservation_failed`,
   заявка передається диспетчеру з причиною `no_free_slot`.
5. Після відмови чи таймауту майстра підбір повторюється без нього з
   новою спробою. Кількість спроб обмежена `max_attempts`; після
   вичерпання — диспетчер із причиною `attempts_exhausted`.

## 4. HTTP API сервісу (ПЗ3)

| Метод і шлях | Роль | Що робить |
|---|---|---|
| `GET /queue` | dispatcher | Черга нерозібраних заявок |
| `GET /assignments/{id}/candidates` | dispatcher | Активні майстри для ручного вибору: чи підходять за типом робіт і районом, скільки нарядів попереду |
| `POST /assignments/{id}/manual` | dispatcher | Призначити майстра вручну (`{master_id}`); диспетчер може обрати й майстра іншого профілю |
| `GET /assignments/{id}` | dispatcher, майстер наряду | Картка наряду |
| `GET /my/assignments` | master | Мої наряди |
| `POST /assignments/{id}/accept` | master, лише власний наряд | Прийняти наряд |
| `POST /assignments/{id}/reject` | master, лише власний наряд | Відмовитися з поясненням |
| `POST /assignments/{id}/reassign` | dispatcher | Перепризначити наряд іншому майстру (ПЗ4, необов'язково) |

Стан ПЗ4 у `integration/pz4`: Celery/Redis виконують прострочені таймаути,
компенсації та повторний підбір; додано `reassign` для `ISSUED` і метрики
саги. `ACCEPTED` не перепризначається: Requests уже має `in_progress`,
для якого пізня відмова не повинна повертати заявку назад. Це уточнення
інтеграції, описане в [плані](plan-pz4-pz5.md), без зміни payload подій.

Перевірка на рівні операції: підтвердити наряд може лише той майстер,
якому його видано (`master_id` наряду = ідентифікатор із токена), а не
будь-який користувач із роллю `master`.

## 5. Взаємодія в процесі видачі наряду

![Послідовність видачі наряду](img/saga-sequence.png)
