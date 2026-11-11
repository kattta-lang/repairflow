# Сервіс «Ресурси» — схема БД, календар і склад

Відповідальна: Марія. Задачі спринту 2 (ПЗ2) за звітом ПЗ1: схема БД,
структура календаря та складу. Обидві спираються на контракт
([contracts.md](contracts.md)), узгоджений до написання коду.

Сервіс володіє двома дефіцитними ресурсами — часом майстрів і
матеріалами на складі — та довідником майстрів. Він виконує команди
резервування й звільнення і не знає, частиною якого процесу вони є:
логіка підбору й відкату живе в Призначенні.

## 1. Схема бази даних `resources`

![Схема БД сервісу Ресурси](img/resources-db.png)

### Майстри й календар

**`master`** — довідник майстрів.

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `id` | UUID | PK | Дорівнює ідентифікатору користувача-майстра в Auth |
| `full_name`, `phone` | TEXT | NOT NULL | Ідуть у `master.updated` |
| `specializations` | TEXT[] | NOT NULL, ⊆ `work_type` | |
| `districts` | TEXT[] | NOT NULL | Коди районів зі спільних значень |
| `active` | BOOLEAN | NOT NULL, default true | `false` — майстер не отримує нових броней |
| `version` | BIGINT | NOT NULL | Зростає з кожною зміною; іде в `master.updated` |
| `created_at`, `updated_at` | TIMESTAMPTZ | | |

**`work_schedule`** — тижневий робочий графік.

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `master_id` | UUID | PK, FK → `master` | |
| `weekday` | SMALLINT | PK, 1–7 | Понеділок = 1 |
| `start_time`, `end_time` | TIME | `end > start` | Місцевий час, `Europe/Kyiv` |

**`slot_booking`** — бронь часу майстра.

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `id` | UUID | PK | `slot_id` у повідомленнях |
| `master_id` | UUID | FK → `master` | |
| `assignment_id`, `attempt` | UUID, INT | UNIQUE разом | Одна бронь на спробу — основа ідемпотентності |
| `request_id` | UUID | NOT NULL | |
| `period` | TSTZRANGE | NOT NULL | Заброньований інтервал `[from, to)` |
| `status` | TEXT | CHECK | `reserved` · `released` |
| `created_at`, `released_at` | TIMESTAMPTZ | | |

Головне обмеження таблиці:

```sql
EXCLUDE USING gist (master_id WITH =, period WITH &&) WHERE (status = 'reserved')
```

Дві активні броні одного майстра не можуть перетинатися — це гарантує
сама база, а не код сервісу. Перевірено на образі `postgres:16-alpine`:
броні 10:00–12:00 і 12:00–14:00 співіснують, бронь 11:00–13:00
відхиляється. Потрібне розширення `btree_gist`.

### Склад

**`material`** — номенклатура й залишки.

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `id` | UUID | PK | `material_id` у повідомленнях |
| `sku` | TEXT | UNIQUE | Артикул |
| `name`, `unit` | TEXT | NOT NULL | Назва, одиниця (шт, м) |
| `on_hand` | INT | ≥ 0 | Фізично на складі |
| `reserved` | INT | ≥ 0, ≤ `on_hand` | Зарезервовано під наряди |
| `updated_at` | TIMESTAMPTZ | | |

Доступно до резервування: `on_hand − reserved`. Обмеження
`reserved ≤ on_hand` — остання лінія захисту від продажу «в мінус».

**`work_kit`** — типовий комплект матеріалів за типом робіт.

| Колонка | Тип | Обмеження |
|---|---|---|
| `work_type` | TEXT | PK |
| `material_id` | UUID | PK, FK → `material` |
| `quantity` | INT | > 0 |

Використовується, коли `reserve.materials` приходить з `items = null`.
Комплект — дані, які диспетчер змінює без перевипуску сервісу.

**`material_reservation`** і **`material_reservation_item`** — резерв під
наряд і його позиції.

| Колонка | Тип | Обмеження | Опис |
|---|---|---|---|
| `id` | UUID | PK | `reservation_id` у повідомленнях |
| `assignment_id`, `attempt` | UUID, INT | UNIQUE разом | Один резерв на спробу |
| `request_id` | UUID | NOT NULL, індекс | Для списання за `request.closed` |
| `status` | TEXT | CHECK | `reserved` · `released` · `consumed` |
| `created_at`, `closed_at` | TIMESTAMPTZ | | |
| позиції: `reservation_id`, `material_id`, `quantity` | | PK (`reservation_id`, `material_id`) | Що саме зарезервовано |

### Службові таблиці

**`closed_attempt`** — пари `assignment_id` + `attempt`, для яких ресурс уже
звільнено. PK (`assignment_id`, `attempt`, `resource`), де `resource` —
`slot` або `materials`. Запізніла команда резервування для закритої пари
відхиляється з причиною `attempt_closed`, інакше ресурс залишився б
заблокованим за процесом, який уже завершився.

**`outbox`**, **`processed_message`** — однакові для всіх сервісів
([infrastructure.md](infrastructure.md), розділ 8).

## 2. Календар майстра

![Календар майстра: пошук вільного часу](img/resources-calendar.png)

Календар — це не таблиця слотів, а дві речі: тижневий **робочий графік**
і **броні**. Вільний час = робочий час дня мінус активні броні. Слоти
заздалегідь не генеруються, тож тривалість робіт може бути будь-якою.

Обробка `reserve.slot` — команда несе впорядкований список
майстрів-кандидатів:

1. Пара `assignment_id` + `attempt` у `closed_attempt` → `slot.reservation_failed` (`attempt_closed`).
2. Бронь для цієї пари вже є → повторно опублікувати `slot.reserved` з тим
   самим майстром і часом. Повторна доставка не створює другої броні.
3. Неактивні кандидати пропускаються.
4. Для кожного кандидата варіанти — початки з кроком 30 хв від
   `window.from` до `window.to − duration`, які повністю потрапляють у його
   робочий графік дня й не перетинаються з його активними бронями.
5. Варіанти всіх кандидатів упорядковуються: спершу раніший час, при
   однаковому — кандидат, що стоїть у списку раніше (менше завантажений).
   Це правило підбору з ПЗ1: «найближче вікно, при рівних умовах менше
   завантаження».
6. Варіанти перебираються по черзі: `INSERT` броні в savepoint; конфлікт
   обмеження `EXCLUDE` (вікно щойно зайняла інша заявка) — наступний варіант.
7. Перший успішний — `slot.reserved` з обраним `master_id` в outbox у тій
   самій транзакції. Жоден не підійшов — `slot.reservation_failed` (`no_free_slot`).

Конкурентний доступ: дві паралельні команди на того самого майстра не
можуть забронювати перетинні інтервали — друга отримає конфлікт від
бази й перейде до наступного кандидата. Додаткових блокувань у коді не
потрібно.

`release.slot`: бронь → `released`, пара → `closed_attempt`,
`slot.released` публікується завжди, навіть якщо броні не було.

## 3. Склад

Обробка `reserve.materials`:

1. Пара в `closed_attempt` → `materials.reservation_failed` (`attempt_closed`).
2. Резерв для пари вже є → повторно опублікувати `materials.reserved`.
3. Позиції — з `items` команди або з `work_kit` для `work_type`. Невідомий
   матеріал → `unknown_material`.
4. В одній транзакції: `SELECT … FOR UPDATE` усіх потрібних матеріалів у
   порядку `id` (однаковий порядок блокувань — без взаємних блокувань),
   перевірка `on_hand − reserved ≥ quantity` для кожної позиції.
5. Чогось не вистачає → `materials.reservation_failed`
   (`insufficient_stock`) з повним переліком `missing`; нічого не
   резервується частково.
6. Вистачає всього → `reserved += quantity`, запис резерву й позицій,
   `materials.reserved` в outbox.

`release.materials`: `reserved −= quantity` за позиціями, резерв →
`released`, пара → `closed_attempt`, `materials.released` — завжди.

`request.closed` (черга `resources.events`): активний резерв заявки →
`consumed`, `on_hand −= quantity` і `reserved −= quantity`. Матеріали
витрачено, залишок на складі зменшився.

## 4. Довідник майстрів

Будь-яка зміна майстра — створення, зміна спеціалізацій чи районів,
деактивація — збільшує `version` і в тій самій транзакції пише в outbox
`master.updated` з **повним** станом майстра. Початкові дані (seed) теж
публікуються так, інакше проєкція в Призначенні буде порожньою.
Деактивований майстер зберігає наявні броні, але нових не отримує.

## 5. HTTP API (ПЗ3)

| Метод і шлях | Роль | Що робить |
|---|---|---|
| `GET /masters` | dispatcher | Довідник майстрів |
| `POST /masters` | dispatcher | Додати майстра (id — користувач Auth з роллю `master`) |
| `PATCH /masters/{id}` | dispatcher | Змінити дані або деактивувати → `master.updated` |
| `PUT /masters/{id}/schedule` | dispatcher | Робочий графік |
| `GET /masters/{id}/calendar?from=&to=` | dispatcher, сам майстер | Броні в календарі |
| `GET /materials` | dispatcher | Залишки: на складі, зарезервовано, доступно |
| `POST /materials`, `POST /materials/{id}/receipts` | dispatcher | Новий матеріал, прихід на склад |
| `PUT /work-kits/{work_type}` | dispatcher | Типовий комплект |
| `POST /internal/messages` | лише мережа Docker | Команди й `request.closed` на ПЗ3 |

## 6. Задачі на наступні спринти

- **ПЗ3:** міграції бази за цією схемою (з `btree_gist`); довідник
  майстрів зі спеціалізаціями й районами; робочий графік і календар із
  бронюванням; склад із залишками й резервами; seed-дані; прийом команд
  через `/internal/messages`.
- **ПЗ4:** споживачі `resources.commands` і `resources.events`, публікатор
  outbox; перевірка конкурентного бронювання під навантаженням.
