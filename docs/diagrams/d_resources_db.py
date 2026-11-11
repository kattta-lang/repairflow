from svglib import SVG, C
from d_db import table, ROW

A, G = "#2563eb", "#059669"


def build():
    s = SVG(1140, 1120)
    # ── left column: masters and calendar ──
    lx, lw = 50, 500
    master = [("id", "UUID", "PK"), ("full_name, phone", "TEXT", ""), ("specializations", "TEXT[]", ""),
              ("districts", "TEXT[]", ""), ("active", "BOOLEAN", ""), ("version", "BIGINT", ""),
              ("created_at, updated_at", "", "")]
    y0 = 20
    h0 = table(s, lx, y0, lw, "master", master, A, "#dbeafe", "довідник майстрів")
    sched = [("master_id", "UUID", "PK FK"), ("weekday", "SMALLINT", "PK"), ("start_time, end_time", "TIME", "")]
    y1 = y0 + h0 + 26
    h1 = table(s, lx, y1, lw, "work_schedule", sched, note="тижневий графік")
    book = [("id", "UUID", "PK"), ("master_id", "UUID", "FK"), ("assignment_id, attempt", "", "UQ"),
            ("request_id", "UUID", ""), ("period", "TSTZRANGE", ""), ("status", "TEXT", "CHECK"),
            ("created_at, released_at", "", "")]
    y2 = y1 + h1 + 26
    h2 = table(s, lx, y2, lw, "slot_booking", book, note="бронь часу")
    s.text(lx, y2 + h2 + 24, "EXCLUDE (master_id =, period &&) WHERE status = 'reserved'", size=15,
           color="#b91c1c", mono=True)
    closed = [("assignment_id, attempt", "", "PK"), ("resource", "TEXT", "PK"), ("closed_at", "TIMESTAMPTZ", "")]
    y3 = y2 + h2 + 54
    table(s, lx, y3, lw, "closed_attempt", closed, "#94a3b8", "#f1f5f9", "закриті спроби")

    mid = y0 + 40 + 18 - 5
    for yy in (y1 + 40 + 13, y2 + 40 + ROW + 13):
        s.line([(lx, yy), (28, yy), (28, mid), (lx, mid)], color=A, width=1.8)

    # ── right column: warehouse ──
    rx, rw = 610, 480
    mat = [("id", "UUID", "PK"), ("sku", "TEXT", "UQ"), ("name, unit", "TEXT", ""), ("on_hand", "INT", "≥0"),
           ("reserved", "INT", "≤on_hand"), ("updated_at", "TIMESTAMPTZ", "")]
    r0 = 20
    m0 = table(s, rx, r0, rw, "material", mat, G, "#d1fae5", "склад")
    kit = [("work_type", "TEXT", "PK"), ("material_id", "UUID", "PK FK"), ("quantity", "INT", ">0")]
    r1 = r0 + m0 + 26
    m1 = table(s, rx, r1, rw, "work_kit", kit, G, "#ecfdf5", "типовий комплект")
    res = [("id", "UUID", "PK"), ("assignment_id, attempt", "", "UQ"), ("request_id", "UUID", ""),
           ("status", "TEXT", "CHECK"), ("created_at, closed_at", "", "")]
    r2 = r1 + m1 + 26
    m2 = table(s, rx, r2, rw, "material_reservation", res, G, "#ecfdf5", "резерв під наряд")
    item = [("reservation_id", "UUID", "PK FK"), ("material_id", "UUID", "PK FK"), ("quantity", "INT", ">0")]
    r3 = r2 + m2 + 26
    table(s, rx, r3, rw, "material_reservation_item", item, G, "#ecfdf5")

    mat_id = r0 + 40 + 18 - 5
    edge = rx + rw
    for yy in (r1 + 40 + ROW + 13, r3 + 40 + ROW + 13):
        s.line([(edge, yy), (1114, yy), (1114, mat_id), (edge, mat_id)], color=G, width=1.8)
    res_id = r2 + 40 + 18 - 5
    it_res = r3 + 40 + 13
    s.line([(rx, it_res), (585, it_res), (585, res_id), (rx, res_id)], color=G, width=1.8)

    ty = r3 + 40 + ROW * 3 + 50
    for i, ln in enumerate(["Доступно: on_hand − reserved.",
                            "master.id = користувач-майстер в Auth.",
                            "assignment_id, request_id — id чужих сервісів, без FK.",
                            "outbox, processed_message — як у всіх сервісах."]):
        s.text(rx, ty + i * 26, ln, size=16, color="#475569")
    return s
