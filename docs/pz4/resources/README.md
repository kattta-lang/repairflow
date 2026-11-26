# ПЗ4 — Resources Service, Марія Буряківська

Гілка `mb/pz4-resources` використовує готовий AMQP-каркас Андрія
з `ak/pz4-requests` (`ee96dd0`). Контракти, залежності та міграції не змінено.

Перевірено 26.11.2026:

| Перевірка | Результат | Доказ |
|---|---|---|
| Resources: спільні, unit-, API-, міграційні й AMQP-тести | 183 успішні, 0 пропусків | [resources.xml](results/resources.xml) |
| Повний стек Requests + Assignment + Resources через RabbitMQ | S1–S5 успішні | [e2e-amqp.xml](results/e2e-amqp.xml), [стани](results/scenarios-amqp.json) |
| Диспетчер у Chrome | 12 успішних перевірок | [browser.json](results/browser.json) |

Усунено виявлене навантажувальним тестом взаємне блокування GiST-вставок:
кандидати блокуються в порядку ID до вибору вікна. `EXCLUDE` збережено.
Нові фільтри календаря та складу працюють локально з наявними API.

Повтор тестів: задайте окремий `PZ4_TEST_PASSWORD` у поточному середовищі та
виконайте з кореня репозиторію:

```powershell
docker compose -f infra/requests-test/compose.yml -f infra/resources-test.override.yml config --quiet
docker compose -f infra/requests-test/compose.yml -f infra/resources-test.override.yml run --rm --build tests pytest -q --junitxml=/results/resources.xml
```

Використовуйте лише цей окремий тестовий проєкт: AMQP-fixture очищує його
тестові черги перед кожною перевіркою. Тимчасові PostgreSQL-бази створює
наявний test harness. Для S1–S5 використано окремий повний стенд
`repairflow-mb-pz4-full`, де всі сервіси мають `MESSAGING_TRANSPORT=amqp`.
Сценарії — наявні `tests/e2e/test_pz4.py`; секрети стенда не збережено в Git.

Початковий невдалий прогін (182 успішні, 1 помилка через deadlock) не
підміняє фінальний результат: наведений XML отримано після виправлення.
Рев’ю та публікацію змін не виконано.

