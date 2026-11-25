"""M5: демонстраційні дані через API. Запуск усередині мережі Compose.

    docker cp scripts/seed.py rf-auth:/tmp/repairflow-seed.py
    docker compose exec -T auth python /tmp/repairflow-seed.py

Копіювання файлу зберігає UTF-8 також у Windows PowerShell 5.1.
Скрипт не читає бази, не друкує токени й не видаляє наявні дані.
"""

import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen

AUTH = os.getenv("RF_AUTH_URL", "http://auth:8000")
RESOURCES = os.getenv("RF_RESOURCES_URL", "http://resources:8000")
DISTRICTS = ["shevchenkivskyi", "kyivskyi", "saltivskyi", "nemyshlianskyi", "industrialnyi",
             "slobidskyi", "osnovianskyi", "kholodnohirskyi", "novobavarskyi"]
WORK_TYPES = ["electrical", "plumbing", "appliance"]
MASTER_NAMES = ["Олена Коваль", "Іван Бондар", "Марія Мельник", "Петро Шевченко", "Анна Ткаченко", "Олег Романенко"]


def api(base, path, method="GET", body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urlopen(request, timeout=20) as response:
            data = response.read()
            return json.loads(data) if data else None
    except HTTPError as exc:
        raise RuntimeError(f"{method} {path}: HTTP {exc.code}") from None


def seed():
    email = os.getenv("AUTH_BOOTSTRAP_DISPATCHER_EMAIL", "dispatcher@example.com")
    token = api(AUTH, "/dev/login", "POST", {"email": email})["access_token"]
    users = {u["email"]: u for u in api(AUTH, "/users", token=token)}
    masters = {m["id"]: m for m in api(RESOURCES, "/masters", token=token)}
    schedule = {"days": [{"weekday": day, "start_time": "08:00", "end_time": "18:00"} for day in range(1, 8)]}
    for index in range(6):
        address = f"demo.master{index + 1}@example.com"
        name = MASTER_NAMES[index]
        phone = f"+38000000010{index}"
        user = users.get(address)
        if user is None:
            user = api(AUTH, "/users", "POST", {"email": address, "role": "master", "full_name": name, "phone": phone}, token)
        if user["role"] != "master" or not user["active"]:
            raise RuntimeError(f"Обліковий запис {address} існує з іншою роллю або вимкнений")
        if user["id"] not in masters:
            master = api(RESOURCES, "/masters", "POST", {"id": user["id"], "full_name": name, "phone": phone,
                         "specializations": [WORK_TYPES[index // 2]], "districts": DISTRICTS}, token)
            api(RESOURCES, f"/masters/{master['id']}/schedule", "PUT", schedule, token)
        elif not masters[user["id"]]["schedule"]:
            api(RESOURCES, f"/masters/{user['id']}/schedule", "PUT", schedule, token)
    if "demo.client@example.com" not in users:
        api(AUTH, "/users", "POST", {"email": "demo.client@example.com", "role": "client", "full_name": "Демо-клієнт"}, token)
    materials = {m["sku"]: m for m in api(RESOURCES, "/materials", token=token)}
    for work_type, name in zip(WORK_TYPES, ["Кабель", "Ущільнювач", "Запобіжник"]):
        sku = "DEMO-" + work_type.upper()
        material = materials.get(sku)
        if material is None:
            material = api(RESOURCES, "/materials", "POST", {"sku": sku, "name": name, "unit": "шт", "on_hand": 100}, token)
        # Повторний запуск не поповнює й не обнуляє наявні залишки.
        kit = api(RESOURCES, f"/work-kits/{work_type}", token=token)
        if not kit["items"]:
            api(RESOURCES, f"/work-kits/{work_type}", "PUT", {"items": [{"material_id": material["id"], "quantity": 2}]}, token)
    print("Seed готовий: 6 майстрів із графіками, демо-клієнт, матеріали та комплекти для 3 типів робіт.")


if __name__ == "__main__":
    seed()
