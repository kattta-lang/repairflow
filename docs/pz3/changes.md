# RepairFlow — змінені файли та локальні коміти ПЗ3

Перелік відносно актуального origin/main. Первинні SQL A1 і M1 збережено.
Зміни app/core, Auth, Assignment, Compose та залежностей відсутні.

## Файли

```text
docs/guide-requests.md
docs/guide-resources.md
docs/pz3/architecture.svg
docs/pz3/changes.md
docs/pz3/RepairFlow-PZ3.pdf
docs/pz3/report.html
docs/pz3/report.md
docs/pz3/results/assignment.xml
docs/pz3/results/auth.xml
docs/pz3/results/browser-core.txt
docs/pz3/results/browser-pz3.json
docs/pz3/results/correlation.log
docs/pz3/results/e2e.xml
docs/pz3/results/requests.xml
docs/pz3/results/resources.xml
docs/pz3/results/scenarios.json
docs/pz3/results/verification.json
docs/pz3/screenshots/client-assigned.png
docs/pz3/screenshots/client-closed.png
docs/pz3/screenshots/core/dispatcher.png
docs/pz3/screenshots/core/index.png
docs/pz3/screenshots/core/status.png
docs/pz3/screenshots/dispatcher-masters.png
docs/pz3/screenshots/dispatcher-warehouse.png
docs/pz3/screenshots/master-in-progress.png
docs/requests-service.md
docs/resources-service.md
frontend/client.html
frontend/dispatcher.html
frontend/js/pages/client.js
frontend/js/pages/dispatcher-resources.js
frontend/js/pages/master-requests.js
frontend/master.html
README.md
scripts/build_pz3_report.py
scripts/check_frontend.mjs
scripts/check_pz3.mjs
scripts/open_demo.mjs
scripts/print_report.mjs
scripts/seed.py
scripts/verify_pz3.py
services/requests/app/handlers.py
services/requests/app/main.py
services/requests/app/models.py
services/requests/app/routes.py
services/requests/app/service.py
services/requests/app/status.py
services/requests/migrations/001_requests.sql
services/requests/migrations/002_request_attempt_state.sql
services/requests/tests/svc/conftest.py
services/requests/tests/svc/test_api.py
services/requests/tests/svc/test_migrations.py
services/requests/tests/svc/test_status.py
services/resources/app/catalog.py
services/resources/app/domain.py
services/resources/app/handlers.py
services/resources/app/main.py
services/resources/app/models.py
services/resources/app/routes.py
services/resources/migrations/001_resources.sql
services/resources/tests/svc/conftest.py
services/resources/tests/svc/test_api.py
services/resources/tests/svc/test_domain.py
services/resources/tests/svc/test_migrations.py
tests/e2e/test_pz3.py
```

## Коміти до додавання артефактів звіту

```text
ee3bfb4 test(pz3): verify integrated scenarios and browser workflows
2d657f2 merge: integrate Resources PZ3 locally
be390f0 merge: integrate Requests PZ3 locally
fd27561 feat(resources): add M5 demo seed and M6 dispatcher screens
519c3e1 feat(resources): implement M2-M4 reservations and M7 domain tests
cf90193 feat(requests): add A5 client and master screens
24f0a8d feat(requests): implement A2-A4 transactional API and event handlers
47b6926 feat(requests): add A6 status model and unit tests
5566ce0 feat(resources): add M1 database migrations and tests
1b9e0c4 feat(requests): add A1 database migrations and tests
f0735ca Merge branch 'main' into mb/M1-migrations
ddfe3ed Merge branch 'main' into ak/A1-migrations
50d5cee Інструкція для сервісу Ресурси: задачі M1–M7, запуск, правила, промпт
b381138 Інструкція для сервісу Заявки: задачі A1–A6, запуск, правила, промпт
```

Фінальний коміт документації додає цей перелік, PDF, HTML, скриншоти,
JUnit та інші фактичні докази. Нові коміти залишаються локальними.
