"""Перегенерація діаграм документації в docs/img.

Кожна діаграма — модуль d_<назва>.py, що будує SVG (svglib.py). Скрипт
рендерить SVG у PNG через headless Chrome і обрізає білі поля.

    cd docs/diagrams
    python render.py              # усі діаграми
    python render.py states db    # лише вибрані

Потрібні: Python 3 з Pillow і Google Chrome.
"""
import importlib
import pathlib
import subprocess
import sys

from PIL import Image, ImageChops

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE.parent / "img"
BUILD = HERE / "build"

# модуль → файл у docs/img
NAMES = {
    "infra": "infrastructure.png",
    "topology": "rabbitmq-topology.png",
    "startup": "startup-order.png",
    "db": "assignment-db.png",
    "states": "saga-states.png",
    "sequence": "saga-sequence.png",
    "requests_db": "requests-db.png",
    "request_states": "request-states.png",
    "resources_db": "resources-db.png",
    "calendar": "resources-calendar.png",
}


def trim(path, pad=16):
    im = Image.open(path).convert("RGB")
    bg = Image.new("RGB", im.size, (255, 255, 255))
    bbox = ImageChops.difference(im, bg).getbbox()
    if bbox:
        l, t, r, b = bbox
        im = im.crop((max(l - pad, 0), max(t - pad, 0), min(r + pad, im.width), min(b + pad, im.height)))
    im.save(path, optimize=True)
    return im.size


def main(names):
    sys.path.insert(0, str(HERE))
    BUILD.mkdir(exist_ok=True)
    for name in names:
        svg = importlib.import_module(f"d_{name}").build()
        html = BUILD / f"{name}.html"
        html.write_text(svg.html(), encoding="utf-8")
        png = OUT / NAMES[name]
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        "--force-device-scale-factor=2", f"--window-size={svg.w},{svg.h}",
                        f"--screenshot={png}", html.as_uri()],
                       check=False, capture_output=True, timeout=60)
        print(name, "->", png.name, trim(png))


if __name__ == "__main__":
    main(sys.argv[1:] or list(NAMES))
