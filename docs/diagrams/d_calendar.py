from svglib import SVG, C

X0, PX = 140, 110          # x of 08:00 and px per hour
T = lambda h: X0 + (h - 8) * PX


def build():
    s = SVG(1400, 820)
    s.text(40, 34, "Календар одного кандидата: вікно 10:00–17:00, тривалість 120 хв",
           size=19, weight=700, color="#0f172a")

    # time axis
    ay = 80
    for h in range(8, 20):
        x = T(h)
        s.raw(f'<line x1="{x}" y1="{ay}" x2="{x}" y2="490" stroke="#e2e8f0" stroke-width="1"/>')
        s.text(x, ay - 8, f"{h:02d}:00", size=14, anchor="middle", color="#64748b", mono=True)

    def band(y, h0, h1, label, stroke, fill, dashed=False, text_color="#0f172a", hgt=44):
        s.rect(T(h0), y, T(h1) - T(h0), hgt, stroke, fill, rx=6, width=2, dashed=dashed)
        s.text((T(h0) + T(h1)) / 2, y + hgt / 2 + 6, label, size=15, anchor="middle", color=text_color)

    rows = [("Робочий графік", 100), ("Броні", 160), ("Вікно клієнта", 220), ("Кандидати", 280), ("Результат", 430)]
    for name, y in rows:
        s.text(30, y + 28, name, size=16, weight=600, color="#334155")

    band(100, 9, 18, "work_schedule: 09:00–18:00 (Europe/Kyiv)", "#059669", "#ecfdf5")
    band(160, 9.5, 11.5, "reserved", "#2563eb", "#dbeafe")
    band(160, 12, 14, "reserved", "#2563eb", "#dbeafe")
    band(160, 15, 16, "released", "#94a3b8", "#f8fafc", dashed=True, text_color="#64748b")
    band(220, 10, 17, "window: 10:00–17:00", "#ea580c", "#fff7ed")

    # candidates on a 30-minute grid
    starts = [10 + 0.5 * i for i in range(11)]  # 10:00 .. 15:00
    busy = [(9.5, 11.5), (12, 14)]
    y = 280
    chosen = None
    for i, st in enumerate(starts):
        en = st + 2
        conflict = any(st < b1 and en > b0 for b0, b1 in busy)
        yy = y + (i % 4) * 34
        if chosen is None and not conflict:
            chosen = (st, en)
            s.rect(T(st), yy, T(en) - T(st), 26, "#059669", "#bbf7d0", rx=5, width=2.4)
            s.text(T(st) + 8, yy + 19, f"{int(st):02d}:{int(st % 1 * 60):02d} ✓ найраніший вільний", size=14,
                   color="#064e3b", weight=600)
            break
        s.rect(T(st), yy, T(en) - T(st), 26, "#fca5a5", "#fef2f2", rx=5, width=1.5)
        s.text(T(st) + 8, yy + 19, f"{int(st):02d}:{int(st % 1 * 60):02d} ✗", size=13, color="#991b1b", mono=True)

    band(430, chosen[0], chosen[1], "нова бронь 14:00–16:00", "#059669", "#bbf7d0", text_color="#064e3b")
    s.text(T(chosen[1]) + 14, 450, "released 15:00–16:00 не заважає:", size=14, color="#475569")
    s.text(T(chosen[1]) + 14, 470, "EXCLUDE враховує лише reserved", size=14, color="#475569")

    notes = [
        "1. Для кожного кандидата — початки з кроком 30 хв, що вміщують 120 хв у вікно клієнта й у його графік.",
        "2. Обирається найраніший варіант серед усіх кандидатів; при однаковому часі — перший у списку.",
        "3. Бронь — INSERT у savepoint; перетин з активною бронню відхиляє EXCLUDE, береться наступний варіант.",
    ]
    for i, n in enumerate(notes):
        s.text(40, 530 + i * 28, n, size=16, color="#334155")

    # warehouse panel
    s.text(40, 660, "Склад: резервування матеріалу", size=19, weight=700, color="#0f172a")

    def stock(y, label, on_hand, reserved, extra=0):
        unit = 60
        s.text(40, y + 22, label, size=15, color="#334155")
        x = 300
        s.rect(x, y, on_hand * unit, 32, "#059669", "#ecfdf5", rx=4, width=1.5)
        s.rect(x, y, reserved * unit, 32, "#2563eb", "#dbeafe", rx=4, width=1.5)
        if extra:
            s.rect(x + reserved * unit, y, extra * unit, 32, "#2563eb", "#93c5fd", rx=4, width=1.5)
        s.text(x + on_hand * unit + 14, y + 22,
               f"on_hand {on_hand} · reserved {reserved + extra} · доступно {on_hand - reserved - extra}",
               size=15, color="#334155", mono=True)

    stock(680, "до reserve.materials", 10, 4)
    stock(728, "після резерву 3 шт", 10, 4, 3)
    s.text(40, 796, "Перевірка й резерв усіх позицій — одна транзакція з SELECT … FOR UPDATE у порядку id; "
           "нестача хоча б однієї — нічого не резервується.", size=15, color="#475569")
    return s
