#!/usr/bin/env python3
"""Копіює шаблон сервісу (templates/service) у кожен сервіс.

    python scripts/sync_template.py          скопіювати
    python scripts/sync_template.py --check  лише перевірити, нічого не змінюючи

Шаблон — спільна основа сервісу (перевірка токена, correlation ID,
міграції, повідомлення, тестова обв'язка). Сервіси не імпортують код один
одного навіть на рівні шаблону: кожен має власну копію. Щоб копії не
розійшлися, файли нижче генеруються — їх змінюють лише в шаблоні.

Додатково перевіряється, що requirements.txt кожного сервісу містить усі
залежності шаблону. Лише стандартна бібліотека: запускається будь-яким
Python 3.
"""

import argparse
import filecmp
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "service"
SERVICES = ["auth", "requests", "resources", "assignment", "notifications"]

# Шляхи відносно кореня шаблону: файли й теки, які повністю належать шаблону.
GENERATED_FILES = ["Dockerfile", "requirements-dev.txt", "pytest.ini", "tests/conftest.py"]
GENERATED_DIRS = ["app/core", "migrations/core", "tests/core"]
IGNORED = {"__pycache__", ".pytest_cache"}


def _files(directory: Path) -> set[Path]:
    if not directory.exists():
        return set()
    return {
        p.relative_to(directory)
        for p in directory.rglob("*")
        if p.is_file() and not IGNORED.intersection(p.parts)
    }


def _requirement_lines(path: Path) -> list[str]:
    lines = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            lines.append(line)
    return lines


def check_service(name: str) -> list[str]:
    """Повертає перелік розбіжностей між шаблоном і сервісом."""
    service = ROOT / "services" / name
    problems = []
    for rel in GENERATED_FILES:
        src, dst = TEMPLATE / rel, service / rel
        if not dst.exists() or not filecmp.cmp(src, dst, shallow=False):
            problems.append(f"{name}: {rel} відрізняється від шаблону")
    for rel in GENERATED_DIRS:
        src_files, dst_files = _files(TEMPLATE / rel), _files(service / rel)
        for extra in sorted(dst_files - src_files):
            problems.append(f"{name}: {rel}/{extra.as_posix()} немає в шаблоні")
        for f in sorted(src_files):
            dst = service / rel / f
            if not dst.exists() or not filecmp.cmp(TEMPLATE / rel / f, dst, shallow=False):
                problems.append(f"{name}: {rel}/{f.as_posix()} відрізняється від шаблону")
    service_reqs = set(_requirement_lines(service / "requirements.txt"))
    for req in _requirement_lines(TEMPLATE / "requirements.txt"):
        if req not in service_reqs:
            problems.append(f"{name}: requirements.txt не містить «{req}»")
    return problems


def sync_service(name: str) -> None:
    service = ROOT / "services" / name
    for rel in GENERATED_FILES:
        dst = service / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(TEMPLATE / rel, dst)
    for rel in GENERATED_DIRS:
        dst = service / rel
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(TEMPLATE / rel, dst, ignore=shutil.ignore_patterns(*IGNORED))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="лише перевірити")
    args = parser.parse_args()

    if not args.check:
        for name in SERVICES:
            sync_service(name)

    problems = [p for name in SERVICES for p in check_service(name)]
    for p in problems:
        print(p)
    if problems:
        return 1
    print("шаблон однаковий в усіх сервісах" if args.check else "шаблон скопійовано в усі сервіси")
    return 0


if __name__ == "__main__":
    sys.exit(main())
