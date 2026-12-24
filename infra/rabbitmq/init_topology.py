#!/usr/bin/env python3
"""RepairFlow · створення топології RabbitMQ і облікових записів сервісів.

Запускається один раз після того, як брокер став healthy, і через
management HTTP API створює exchanges, черги, прив'язки, а також окремого
користувача брокера для кожного сервісу з мінімальними правами.
Усі операції ідемпотентні, тому повторний запуск нічого не ламає.

Топологія — це матеріалізований контракт подій і команд (docs/contracts.md).
Жоден сервіс не оголошує черги сам і не має на це права (configure = "^$"),
тому контракт один для всіх і не може розійтися між розробниками.

Залежностей немає: лише стандартна бібліотека.
"""

import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HOST = os.environ.get("RABBITMQ_HOST", "rabbitmq")
ADMIN_USER = os.environ["RABBITMQ_ADMIN_USER"]
ADMIN_PASSWORD = os.environ["RABBITMQ_ADMIN_PASSWORD"]

API = f"http://{HOST}:15672/api"
VHOST = "%2F"  # "/" в url-кодуванні
AUTH = base64.b64encode(f"{ADMIN_USER}:{ADMIN_PASSWORD}".encode()).decode()


def call(method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(
        f"{API}/{path}",
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Basic {AUTH}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, resp.read()


def put(path: str, body: dict, label: str | None = None) -> None:
    # Exchanges, черги, користувачі й права створюються PUT, а прив'язки —
    # лише POST (на PUT management API відповідає 405). Повторний POST тієї
    # самої прив'язки нічого не дублює, тож ідемпотентність зберігається.
    method = "POST" if path.startswith("bindings/") else "PUT"
    shown = label or path
    try:
        status, _ = call(method, path, body)
    except urllib.error.HTTPError as exc:
        print(f"  ЗБІЙ  {shown} -> HTTP {exc.code}: {exc.read().decode()[:200]}")
        sys.exit(1)
    print(f"  ок    {shown}  ({status})")


def wait_for_broker(timeout_seconds: int = 120) -> None:
    print("Чекаю на RabbitMQ...")
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            call("GET", "overview")
            print("RabbitMQ доступний.")
            return
        except Exception:
            time.sleep(2)
    print(f"RabbitMQ не піднявся за {timeout_seconds} с.")
    sys.exit(1)


# ─────────────────────────────────────────────────── контракт подій і команд ──

EVENTS = "repairflow.events"      # topic: факти, що вже сталися
COMMANDS = "repairflow.commands"  # direct: адресні вказівки одному виконавцю
DLX = "repairflow.dlx"            # topic: те, що не обробилося

# Хто які події слухає. Ключ — черга, значення — routing keys.
# Сервіс не слухає власних подій: assignment.accepted / rejected / expired
# публікує сам сервіс Призначення, тому вони прив'язані лише до Заявок.
EVENT_SUBSCRIPTIONS = {
    # Сервіс Призначення слухає все, що впливає на стан саги.
    "assignment.events": [
        "request.created",
        "request.cancelled",
        "request.closed",
        "slot.reserved",
        "slot.reservation_failed",
        "slot.released",
        "materials.reserved",
        "materials.reservation_failed",
        "materials.released",
        "master.updated",
    ],
    # Сервіс Заявки веде статус заявки за підсумками процесу призначення.
    "requests.events": [
        "order.issued",
        "assignment.accepted",
        "assignment.rejected",
        "assignment.expired",
        "assignment.failed",
    ],
    # Сервіс Ресурси списує зарезервовані матеріали, коли роботу закрито.
    # Окрема черга, бо resources.commands — лише для адресних команд.
    "resources.events": [
        "request.closed",
    ],
    # Черга сервісу Сповіщень з'явиться на ПЗ5 разом із самим сервісом:
    # черга без споживача лише накопичувала б повідомлення.
}

# Команди адресні: рівно один відповідальний виконавець.
COMMAND_SUBSCRIPTIONS = {
    "resources.commands": [
        "reserve.slot",
        "reserve.materials",
        "release.slot",
        "release.materials",
    ],
}

# Найменші привілеї: кожен сервіс може писати лише в exchanges, куди він
# справді публікує, і читати лише власну чергу. configure = "^$" забороняє
# оголошувати чи видаляти будь-що — топологією володіє лише цей скрипт.
def only(*names: str) -> str:
    """Регулярний вираз, що збігається рівно з переліченими іменами."""
    return "^(" + "|".join(re.escape(n) for n in names) + ")$" if names else "^$"


SERVICE_PERMISSIONS = {
    "auth": {"write": only(EVENTS), "read": only()},
    "requests": {"write": only(EVENTS), "read": only("requests.events")},
    "resources": {"write": only(EVENTS), "read": only("resources.commands", "resources.events")},
    "assignment": {"write": only(EVENTS, COMMANDS), "read": only("assignment.events")},
}

if os.environ.get("RABBITMQ_NOTIFICATIONS_PASSWORD"):
    EVENT_SUBSCRIPTIONS["notifications.events"] = [
        "request.created", "order.issued", "assignment.accepted", "assignment.rejected",
        "assignment.expired", "assignment.failed", "request.cancelled", "request.closed",
    ]
    SERVICE_PERMISSIONS["notifications"] = {"write": only(), "read": only("notifications.events")}


def main() -> None:
    wait_for_broker()

    print("Exchanges:")
    put(f"exchanges/{VHOST}/{EVENTS}", {"type": "topic", "durable": True})
    put(f"exchanges/{VHOST}/{COMMANDS}", {"type": "direct", "durable": True})
    put(f"exchanges/{VHOST}/{DLX}", {"type": "topic", "durable": True})

    print("Черги та їхні dead letter queue:")
    for queue in list(EVENT_SUBSCRIPTIONS) + list(COMMAND_SUBSCRIPTIONS):
        put(
            f"queues/{VHOST}/{queue}",
            {
                "durable": True,
                "arguments": {
                    "x-dead-letter-exchange": DLX,
                    "x-dead-letter-routing-key": f"{queue}.dead",
                },
            },
        )
        put(f"queues/{VHOST}/{queue}.dead", {"durable": True})
        put(
            f"bindings/{VHOST}/e/{DLX}/q/{queue}.dead",
            {"routing_key": f"{queue}.dead"},
        )

    print("Прив'язки подій:")
    for queue, keys in EVENT_SUBSCRIPTIONS.items():
        for key in keys:
            put(
                f"bindings/{VHOST}/e/{EVENTS}/q/{queue}",
                {"routing_key": key},
                label=f"{EVENTS} --{key}--> {queue}",
            )

    print("Прив'язки команд:")
    for queue, keys in COMMAND_SUBSCRIPTIONS.items():
        for key in keys:
            put(
                f"bindings/{VHOST}/e/{COMMANDS}/q/{queue}",
                {"routing_key": key},
                label=f"{COMMANDS} --{key}--> {queue}",
            )

    print("Користувачі сервісів і їхні права:")
    for service, perms in SERVICE_PERMISSIONS.items():
        password = os.environ[f"RABBITMQ_{service.upper()}_PASSWORD"]
        user = urllib.parse.quote(service, safe="")
        # Без тегів: сервіс не має доступу до панелі керування.
        put(f"users/{user}", {"password": password, "tags": ""}, label=f"user {service}")
        put(
            f"permissions/{VHOST}/{user}",
            {"configure": "^$", "write": perms["write"], "read": perms["read"]},
            label=f"permissions {service}: write {perms['write']}, read {perms['read']}",
        )

    print("Топологію створено.")


if __name__ == "__main__":
    main()
