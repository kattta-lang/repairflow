# Сервіс «Заявки» — схема БД і статусна модель

Відповідальний: Андрій. Задачі спринту 2 (ПЗ2) за звітом ПЗ1: схема БД,
статусна модель. Обидві спираються на контракт
([contracts.md](contracts.md)), узгоджений до написання коду.

Сервіс володіє заявкою: текстом звернення, адресою, контактами клієнта,
статусом та історією змін. Майстрами володіють Ресурси, нарядом і
підбором — Призначення. Заявки тримають лише копію імені й телефону
майстра для картки заявки.

## 1. Схема бази даних `requests`

![Схема БД сервісу Заявки](img/requests-db.png)

### `request` — заявка

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `id` | UUID | PK | `request_id` у повідомленнях |
| `client_id` | UUID | NOT NULL | Користувач Auth (`sub` токена), без FK |
| `correlation_id` | UUID | NOT NULL | З `X-Correlation-Id` запиту створення; копіюється в усі повідомлення |
| `work_type` | TEXT | NOT NULL, CHECK | Спільні значення контракту |
| `urgency` | TEXT | NOT NULL, CHECK | `normal` · `urgent` |
| `district` | TEXT | NOT NULL, CHECK | Код району зі спільних значень |
| `address` | TEXT | NOT NULL | Як ввів клієнт |
| `address_key` | TEXT | NOT NULL | Нормалізована адреса (нижній регістр, без зайвих пробілів і розділових знаків) — для історії за адресою |
| `description` | TEXT | NOT NULL, ≤ 2000 | Текст звернення |
| `contact_name` | TEXT | NULL | Персональні дані: нікуди не передаються |
| `contact_phone` | TEXT | NOT NULL | Персональні дані: бачать лише клієнт, майстер заявки й диспетчер |
| `preferred_from`, `preferred_to` | TIMESTAMPTZ | NOT NULL, `to > from` | Бажане вікно |
| `status` | TEXT | NOT NULL, CHECK | Розділ 2 |
| `escalated` | BOOLEAN | NOT NULL, default false | Передано диспетчеру (`assignment.failed`) |
| `escalation_reason` | TEXT | NULL | Причина з `assignment.failed`: `no_candidates` · `no_free_slot` · `attempts_exhausted` · `insufficient_stock` · `unknown_material` |
| `assignment_id` | UUID | NULL | З `order.issued` |
| `attempt` | INT | NOT NULL, default 0 | Остання врахована спроба підбору |
| `master_id` | UUID | NULL | Копія з `order.issued` |
| `master_name`, `master_phone` | TEXT | NULL | Копія для картки заявки |
| `slot_from`, `slot_to` | TIMESTAMPTZ | NULL | Коли приїде майстер |
| `cancelled_by` | TEXT | NULL, CHECK | `client` · `dispatcher` |
| `created_at`, `updated_at`, `closed_at` | TIMESTAMPTZ | | |

Індекси:

- `(client_id, created_at DESC)` — «мої заявки»;
- `(status, district, work_type)` — фільтри диспетчера;
- `(master_id) WHERE status IN ('assigned', 'in_progress')` — заявки майстра;
- `(address_key)` — історія за адресою.

Тип робіт і терміновість на ПЗ3 клієнт обирає у формі. Коли з'явиться
AI-класифікація (додатковий сервіс, ПЗ5), система визначатиме їх з вільного
тексту звернення, а клієнт лише підтверджуватиме — схема від цього не
змінюється.

### `request_history` — історія змін

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `id` | BIGSERIAL | PK | |
| `request_id` | UUID | FK → `request`, NOT NULL | |
| `from_status`, `to_status` | TEXT | | `from_status` порожній при створенні |
| `reason` | TEXT | NOT NULL | `created` · `order_issued` · `accepted` · `rejected` · `expired` · `escalated` · `closed` · `cancelled` · `ignored` |
| `actor` | TEXT | NOT NULL | `client` · `master` · `dispatcher` · `assignment` |
| `actor_id` | UUID | NULL | Користувач, якщо дію виконала людина |
| `message_id` | UUID | NULL | Повідомлення, що спричинило зміну |
| `correlation_id` | UUID | NOT NULL | |
| `detail` | JSONB | NULL | Причина відмови, номер спроби тощо |
| `created_at` | TIMESTAMPTZ | NOT NULL | |

Лише додавання, без змін. Індекс `(request_id, created_at)`. Відповідає на
питання «хто, коли і чому змінив стан заявки».

### `work_type_norm` — нормативні строки (ПЗ4, необов'язково)

| Колонка | Тип | Опис |
|---|---|---|
| `work_type` | TEXT, PK | |
| `reaction_minutes` | INT | За скільки має бути виданий наряд |
| `completion_minutes` | INT | За скільки має бути закрита робота |

Нормативи — дані, а не константи в коді: диспетчер змінює їх без
перевипуску сервісу.

### `outbox`, `processed_message`

Однакові для всіх сервісів, описані в [infrastructure.md](infrastructure.md),
розділ 8.

## 2. Статусна модель

![Статусна модель заявки](img/request-states.png)

| Статус | Назва | Що означає |
|---|---|---|
| `new` | нова | Заявку створено, йде підбір майстра. Прапорець `escalated` — підбір не вдався, заявка в черзі диспетчера |
| `assigned` | призначена | Наряд видано, час і матеріали заброньовано, чекаємо підтвердження майстра |
| `in_progress` | в роботі | Майстер прийняв наряд |
| `closed` | закрита | Майстер закрив роботу — термінальний |
| `cancelled` | скасована | Клієнт або диспетчер скасували — термінальний |

### Переходи

| Тригер | Перехід | Хто і яка перевірка | Що ще в тій самій транзакції |
|---|---|---|---|
| `POST /requests` | — → `new` | Роль `client` | Історія; `request.created` в outbox |
| `order.issued` | `new` → `assigned` | Подія від Призначення, `attempt` ≥ поточного | Копія майстра й часу; `escalated = false` |
| `assignment.accepted` | `assigned` → `in_progress` | `attempt` = поточному | Історія |
| `assignment.rejected`, `assignment.expired` | `assigned` → `new` | `attempt` = поточному | Копію майстра очищено; Призначення вже шукає іншого |
| `assignment.failed` | `new` → `new` | | `escalated = true`, причина |
| `POST /requests/{id}/close` | `in_progress` → `closed` | Роль `master`, `master_id` заявки = `sub` токена | `request.closed` в outbox |
| `POST /requests/{id}/cancel` | `new`, `assigned` → `cancelled` | Клієнт — власник заявки | `request.cancelled` в outbox |
| `POST /requests/{id}/cancel` | `new`, `assigned`, `in_progress` → `cancelled` | Роль `dispatcher` | `request.cancelled` в outbox |

Сервіс не змінює статус за власними припущеннями — лише за діями
користувачів і подіями Призначення.

### Порядок подій

Порядок доставки не гарантовано, тому кожна подія Призначення несе
`attempt`:

- подія зі спробою, меншою за збережену, — застаріла: записується в
  історію з `reason = ignored` і нічого не змінює;
- подія новішої спроби скидає дані попередньої (майстра, час);
- у межах однієї спроби статус рухається лише вперед:
  `new` → `assigned` → `in_progress`. Якщо `assignment.accepted` прийшла
  раніше за `order.issued` тієї самої спроби, статус стає `in_progress`, а
  `order.issued` потім лише доповнює копію майстра;
- події для закритої чи скасованої заявки нічого не змінюють — це
  нормальна гонка, наприклад, з компенсацією в Призначенні.

## 3. Повідомлення

| Напрям | Routing key | Коли |
|---|---|---|
| публікує | `request.created` | Створено заявку |
| публікує | `request.cancelled` | Заявку скасовано |
| публікує | `request.closed` | Майстер закрив роботу |
| отримує | `order.issued` | Наряд видано |
| отримує | `assignment.accepted` | Майстер прийняв наряд |
| отримує | `assignment.rejected`, `assignment.expired` | Майстер відмовився або не встиг підтвердити |
| отримує | `assignment.failed` | Підбір неможливий, заявка в диспетчера |

Поля — у [contracts.md](contracts.md). У `request.created` іде лише те, що
потрібно Призначенню для підбору й наряду; ім'я й телефон клієнта сервіс
не передає нікому.

## 4. Доступ до даних

- Клієнт бачить лише власні заявки (`client_id` = `sub` токена).
- Майстер бачить картку заявки, лише поки вона призначена йому
  (`master_id` = `sub`, статус `assigned` чи `in_progress`) — і лише тоді
  отримує телефон клієнта.
- Диспетчер бачить усі заявки.
- Закрити роботу може лише майстер заявки; скасувати — клієнт-власник
  (до початку робіт) або диспетчер.

## 5. HTTP API (ПЗ3)

| Метод і шлях | Роль | Що робить |
|---|---|---|
| `POST /requests` | client | Створити заявку |
| `GET /requests/my` | client | Мої заявки зі статусами |
| `GET /requests/{id}` | клієнт-власник, майстер заявки, dispatcher | Картка заявки |
| `POST /requests/{id}/cancel` | клієнт-власник, dispatcher | Скасувати |
| `POST /requests/{id}/close` | майстер заявки | Закрити роботу |
| `GET /requests?status=&work_type=&district=&master_id=` | dispatcher | Пошук і фільтрація (ПЗ4) |
| `GET /requests/by-address?address=` | dispatcher | Історія заявок за адресою (ПЗ4) |
| `POST /internal/messages` | лише мережа Docker | Прийом подій Призначення на ПЗ3 |

## 6. Задачі на наступні спринти

- **ПЗ3:** міграції бази за цією схемою; створення заявки; переходи
  життєвого циклу через HTTP; прийом подій Призначення через
  `/internal/messages`; екрани клієнта (створити заявку, мої заявки).
- **ПЗ4:** публікатор outbox і споживач `requests.events`; пошук і
  фільтрація; історія за адресою; необов'язково — нормативні строки.
