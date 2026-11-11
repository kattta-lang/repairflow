# RepairFlow · часті команди.
# Без make — ті самі команди напряму, див. README.
.PHONY: up down logs ps restart clean sync check test test-all e2e

up:        ## підняти всю інфраструктуру
	docker compose up -d --build

down:      ## зупинити
	docker compose down

clean:     ## зупинити й видалити дані
	docker compose down -v

logs:      ## логи всіх сервісів
	docker compose logs -f --tail=100

ps:        ## стан контейнерів
	docker compose ps

restart:   ## перезапустити лише прикладні сервіси
	docker compose restart auth requests resources assignment

sync:      ## скопіювати шаблон сервісу в усі сервіси
	python scripts/sync_template.py

check:     ## перевірити, що шаблон в усіх сервісах однаковий
	python scripts/sync_template.py --check

test:      ## тести одного сервісу: make test s=auth
	docker compose --profile test run --rm --build $(s)-test

test-all:  ## тести всіх сервісів
	for s in auth requests resources assignment; do docker compose --profile test run --rm --build $$s-test || exit 1; done

e2e:       ## наскрізні тести проти запущеного стеку
	docker compose --profile test run --rm --build e2e
