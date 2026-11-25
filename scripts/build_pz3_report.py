"""Перетворення матеріалів ПЗ3 на HTML/PDF на комп'ютері автора.

Використовує наявні локальні Markdown і Chrome; залежності сервісів не змінює.
Запуск: python scripts/build_pz3_report.py
"""

import subprocess
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs" / "pz3"
CSS = """
@page { size: A4; margin: 18mm 17mm; }
body { font: 10.5pt/1.45 Arial, sans-serif; color: #172554; }
h1 { font-size: 23pt; line-height: 1.15; margin-bottom: 18pt; }
h2 { font-size: 15pt; margin-top: 20pt; border-bottom: 2pt solid #eab308; }
h3 { font-size: 12pt; } h1,h2,h3 { break-after: avoid; }
table { border-collapse: collapse; width: 100%; font-size: 9pt; margin: 10pt 0; }
th,td { border: 1px solid #cbd5e1; padding: 5pt; vertical-align: top; }
th { background: #eff6ff; } tr { break-inside: avoid; }
code { font-family: Consolas, monospace; font-size: 8.8pt; overflow-wrap: anywhere; }
pre { white-space: pre-wrap; background: #f1f5f9; padding: 9pt; }
img { max-width: 100%; max-height: 235mm; object-fit: contain; }
p:has(img) { text-align: center; break-inside: avoid; }
a { color: #1d4ed8; } .pagebreak { break-before: page; }
"""


def main():
    body = markdown.markdown((REPORT / "report.md").read_text(encoding="utf-8"), extensions=["tables", "fenced_code"])
    html = REPORT / "report.html"
    html.write_text(f'<!doctype html><html lang="uk"><head><meta charset="utf-8"><title>RepairFlow · ПЗ3</title><style>{CSS}</style></head><body>{body}</body></html>', encoding="utf-8")
    subprocess.run(["node", str(ROOT / "scripts" / "print_report.mjs"), html.as_uri(), str(REPORT / "RepairFlow-PZ3.pdf")],
                   check=True, capture_output=True, timeout=60)
    if not (REPORT / "RepairFlow-PZ3.pdf").read_bytes().startswith(b"%PDF-"):
        raise RuntimeError("PDF не створено")
    print("Створено docs/pz3/report.html і docs/pz3/RepairFlow-PZ3.pdf")


if __name__ == "__main__":
    main()
