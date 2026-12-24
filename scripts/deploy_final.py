"""Локальний Docker Desktop (kind або kubeadm): образи, окремі Secrets та повний стенд ПЗ5.

python scripts/deploy_final.py          — зібрати й розгорнути
python scripts/deploy_final.py --apply  — застосувати маніфести без збірки
Додатково --demo вмикає тестовий вхід для ізольованого навчального стенда.
Наявні Secrets не змінюються; дані не видаляються; перестворюється
лише Job rabbitmq-init, а після збірки перезапускаються Pod застосунку.
"""

import argparse
import json
import secrets
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAMESPACE = "repairflow-final"
SERVICES = ["auth", "requests", "resources", "assignment", "notifications"]


def run(*args, **kwargs):
    return subprocess.run(args, cwd=ROOT, check=True, **kwargs)


def kube(*args, **kwargs):
    return run("kubectl", "-n", NAMESPACE, *args, **kwargs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Застосувати маніфести без збірки")
    parser.add_argument("--demo", action="store_true", help="Увімкнути тестовий вхід без Google")
    args = parser.parse_args()
    context = run("kubectl", "config", "current-context", capture_output=True, text=True).stdout.strip()
    if context != "docker-desktop":
        raise SystemExit("Очікується context docker-desktop; інші кластери не змінюються.")
    run("kubectl", "cluster-info", stdout=subprocess.DEVNULL)
    document = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NAMESPACE}}
    run("kubectl", "apply", "-f", "-", input=json.dumps(document), text=True)

    existing = json.loads(kube("get", "secrets", "-o", "json", capture_output=True, text=True).stdout)
    names = {x["metadata"]["name"] for x in existing["items"]}
    expected = {s + "-secrets" for s in SERVICES} | {"broker-secrets", "redis-secrets", "grafana-secrets"}
    if names & expected and not expected <= names:
        raise SystemExit("Неповний набір Secrets: зупинка без зміни збережених паролів.")
    if not expected <= names:
        claims = json.loads(kube("get", "pvc", "-o", "json", capture_output=True, text=True).stdout)
        if claims["items"]:
            raise SystemExit("Є збережені PVC без Secrets. Потрібно відновити попередні облікові дані; нові паролі не генеруються.")
        redis = secrets.token_hex(20)
        broker = {"RABBITMQ_ADMIN_PASSWORD": secrets.token_hex(20)}
        items = []
        def secret(name, values):
            items.append({"apiVersion": "v1", "kind": "Secret", "type": "Opaque",
                          "metadata": {"name": name, "namespace": NAMESPACE}, "stringData": values})
        for service in SERVICES:
            db, mq = secrets.token_hex(20), secrets.token_hex(20)
            broker["RABBITMQ_" + service.upper() + "_PASSWORD"] = mq
            values = {"DB_PASSWORD": db,
                      "DATABASE_URL": f"postgresql://{service}:{db}@{service}-db:5432/{service}",
                      "RABBITMQ_URL": f"amqp://{service}:{mq}@rabbitmq:5672/"}
            if service == "assignment":values["REDIS_URL"] = f"redis://:{redis}@redis:6379/0"
            secret(service + "-secrets", values)
        secret("broker-secrets", broker)
        secret("redis-secrets", {"REDIS_PASSWORD": redis})
        secret("grafana-secrets", {"ADMIN_PASSWORD": secrets.token_hex(20)})
        kube("apply", "-f", "-", input=json.dumps({"apiVersion": "v1", "kind": "List", "items": items}), text=True)
    print("Secrets готові; значення не виводяться.", flush=True)

    if not args.apply:
        nodes = json.loads(run("kubectl", "get", "nodes", "-o", "json", capture_output=True, text=True).stdout)
        names = {n["metadata"]["name"] for n in nodes["items"]}
        # kind тримає образи окремо, тож їх треба імпортувати; вузол kubeadm
        # («docker-desktop») бере образи прямо з локального Docker.
        node = "desktop-control-plane" if "desktop-control-plane" in names else None
        if not node and names != {"docker-desktop"}:
            raise SystemExit("Очікується Kubernetes у Docker Desktop: kind (desktop-control-plane) або kubeadm (docker-desktop).")
        for service in SERVICES + ["frontend", "e2e"]:
            tag = "repairflow-" + service + ":final"
            context = "services/" + service if service in SERVICES else "frontend" if service == "frontend" else "tests/e2e"
            run("docker", "build", "-t", tag, context)
            if not node:
                continue
            with tempfile.TemporaryDirectory(prefix="repairflow-image-") as folder:
                archive = str(Path(folder) / "image.tar")
                run("docker", "save", "-o", archive, tag)
                run("docker", "cp", archive, node + ":/tmp/repairflow-image.tar")
                run("docker", "exec", node, "ctr", "-n", "k8s.io", "images", "import", "--platform", "linux/amd64", "/tmp/repairflow-image.tar")
    # Завершений Job не запускається повторно: без видалення нова топологія
    # брокера не застосується. Черг і повідомлень це не торкається.
    kube("delete", "job", "rabbitmq-init", "--ignore-not-found")
    if args.demo:
        print("Демо: внутрішній тестовий вхід без Google увімкнено.", flush=True)
    kube("apply", "-k", "infra-demo" if args.demo else "infra")
    kube("wait", "--for=condition=complete", "job/rabbitmq-init", "--timeout=180s")
    if not args.apply:
        # Тег образу незмінний, тож Kubernetes сам не помітить нової збірки.
        for name in SERVICES + ["frontend", "assignment-worker", "assignment-beat"]:
            kube("rollout", "restart", "deployment/" + name)
    kube("rollout", "status", "deployment", "--timeout=300s")
    print("Стенд готовий. Адреси й демонстрація: docs/final-demo.md", flush=True)


if __name__ == "__main__":
    main()
