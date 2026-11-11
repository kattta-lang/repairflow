from svglib import SVG, C

HTTP, EV, CMD = C["http"], C["amqp"], C["cmd"]


def build():
    lanes = [("Клієнт", "фронтенд"), ("Заявки", "requests"), ("Призначення", "assignment"),
             ("Ресурси", "resources"), ("Майстер", "фронтенд")]
    xs = [110, 380, 700, 1020, 1290]
    happy = [
        (0, 1, "POST /api/requests/requests", HTTP, None),
        (1, 2, "request.created", EV, "PENDING"),
        (2, 3, "reserve.slot (список кандидатів)", CMD, None),
        (3, 2, "slot.reserved", EV, "SLOT_RESERVED"),
        (2, 3, "reserve.materials", CMD, None),
        (3, 2, "materials.reserved", EV, "ISSUED"),
        (2, 1, "order.issued → статус «призначена»", EV, None),
        (4, 2, "POST /api/assignment/assignments/{id}/accept", HTTP, "ACCEPTED"),
        (2, 1, "assignment.accepted → «в роботі»", EV, None),
    ]
    alt = [
        (3, 2, "materials.reservation_failed", EV, "COMPENSATING"),
        (2, 3, "release.slot", CMD, None),
        (3, 2, "slot.released", EV, "FAILED"),
        (2, 1, "assignment.failed → черга диспетчера", EV, None),
    ]
    top, step = 110, 50
    y_happy_end = top + 30 + step * len(happy)
    alt_top = y_happy_end + 30
    h = alt_top + 50 + step * len(alt) + 70
    s = SVG(1400, h)

    for (t, sub), x in zip(lanes, xs):
        theme = "actor" if t in ("Клієнт", "Майстер") else "svc"
        s.box(x - 105, 20, 210, 64, t, [sub], theme=theme, title_size=19, line_size=14)
        s.line([(x, 84), (x, h - 40)], color="#cbd5e1", width=1.6, dashed=True, end=False)

    def msg(y, a, b, text, color, state):
        x1, x2 = xs[a], xs[b]
        d = 1 if x2 > x1 else -1
        s.line([(x1 + d * 6, y), (x2 - d * 6, y)], color=color, dashed=(color == CMD))
        mid = (x1 + x2) / 2
        s.label(mid, y - 9, text, size=14, mono=True, color=color)
        if state:
            bx = xs[2] + 100 if a < 2 else xs[2] - 100
            s.badge(bx, y + 2, state, size=12,
                    stroke="#2563eb", fill="#eff6ff", color="#1e3a8a")

    y = top + 30
    for a, b, t, c, st in happy:
        msg(y, a, b, t, c, st)
        y += step

    # alt frame
    s.rect(40, alt_top - 10, 1320, 50 + step * len(alt), "#b91c1c", "none", rx=6, width=1.6, dashed=True)
    s.rect(40, alt_top - 10, 330, 30, "#b91c1c", "#fef2f2", rx=6, width=1.6)
    s.text(52, alt_top + 11, "alt: матеріалів немає на складі", size=14, weight=600, color="#7f1d1d")
    y = alt_top + 50
    for a, b, t, c, st in alt:
        msg(y, a, b, t, c, st)
        y += step

    ly = h - 22
    s.legend_line(60, ly, HTTP, False, "HTTP через шлюз", size=15)
    s.legend_line(360, ly, EV, False, "подія, repairflow.events", size=15)
    s.legend_line(720, ly, CMD, True, "команда, repairflow.commands", size=15)
    s.badge(1150, ly, "STATE", size=12, stroke="#2563eb", fill="#eff6ff", color="#1e3a8a")
    s.text(1195, ly + 5, "стан саги після кроку", size=15)
    return s
