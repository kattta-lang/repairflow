from svglib import SVG, C, FONT

ROW = 25


def table(s, x, y, w, name, cols, theme_color="#2563eb", fill="#eff6ff", note=None):
    h = 40 + ROW * len(cols) + 10
    s.rect(x, y, w, h, theme_color, "#ffffff", rx=8, width=2)
    s.raw(f'<path d="M{x},{y + 8} a8,8 0 0 1 8,-8 h{w - 16} a8,8 0 0 1 8,8 v32 h-{w} z" fill="{fill}" '
          f'stroke="{theme_color}" stroke-width="2"/>')
    s.text(x + 12, y + 27, name, size=19, weight=700, color="#0f172a", mono=True)
    if note:
        s.text(x + w - 10, y + 26, note, size=13, color="#64748b", anchor="end")
    for i, (col, typ, key) in enumerate(cols):
        cy = y + 40 + ROW * i + 18
        weight = 700 if key == "PK" else 400
        s.text(x + 12, cy, col, size=16, weight=weight, mono=True, color="#0f172a")
        s.text(x + w - 12, cy, (key + " " if key else "") + typ, size=15, color="#64748b", anchor="end", mono=True)
    return h


def build():
    s = SVG(1120, 1340)
    A = "#2563eb"
    a_cols = [
        ("id", "UUID", "PK"), ("request_id", "UUID", "UQ"), ("correlation_id", "UUID", ""),
        ("work_type, urgency", "TEXT", ""), ("district", "TEXT", ""), ("address, description", "TEXT", ""),
        ("preferred_from / _to", "TIMESTAMPTZ", ""), ("state", "TEXT", "CHECK"),
        ("attempt / max_attempts", "INT", ""), ("master_id", "UUID", ""),
        ("slot_state", "TEXT", "CHECK"), ("slot_id, slot_from / _to", "", ""),
        ("materials_state", "TEXT", "CHECK"), ("materials_reservation_id", "UUID", ""),
        ("after_compensation", "TEXT", "CHECK"), ("reassign_to", "UUID", ""), ("failure_reason", "TEXT", ""),
        ("assigned_by", "UUID", ""), ("confirm_deadline", "TIMESTAMPTZ", ""),
        ("created_at, updated_at", "TIMESTAMPTZ", ""),
    ]
    ax, ay, aw = 40, 20, 500
    ah = table(s, ax, ay, aw, "assignment", a_cols, A, "#dbeafe", "наряд і стан саги")
    mp = [("master_id", "UUID", "PK"), ("version", "BIGINT", ""), ("full_name, phone", "TEXT", ""),
          ("specializations", "TEXT[]", "GIN"), ("districts", "TEXT[]", "GIN"), ("active", "BOOLEAN", ""),
          ("updated_at", "TIMESTAMPTZ", "")]
    py = ay + ah + 50
    ph = table(s, ax, py, aw, "master_projection", mp, "#059669", "#d1fae5", "копія з Ресурсів")
    my = ay + 40 + ROW * 9 + 13
    s.line([(ax, my), (18, my), (18, py + 53), (ax, py + 53)], color=C["muted"], dashed=True, width=1.8)
    s.label(26, py - 14, "master_id — за id, без FK", size=14, anchor="start", color="#64748b")

    rx, rw = 600, 480
    y = 20
    right = [
        ("saga_step", [("id", "BIGSERIAL", "PK"), ("assignment_id", "UUID", "FK"), ("attempt", "INT", ""),
                       ("step", "TEXT", ""), ("outcome", "TEXT", ""), ("message_id", "UUID", ""),
                       ("detail", "JSONB", ""), ("created_at", "TIMESTAMPTZ", "")], "журнал, лише додавання", 1),
        ("rejected_candidate", [("assignment_id", "UUID", "PK FK"), ("master_id", "UUID", "PK"),
                                ("reason", "TEXT", ""), ("created_at", "TIMESTAMPTZ", "")], None, 0),
        ("queue_item", [("assignment_id", "UUID", "PK FK"), ("priority", "INT", ""), ("reason", "TEXT", ""),
                        ("enqueued_at", "TIMESTAMPTZ", ""), ("resolved_at", "TIMESTAMPTZ", "")], "черга диспетчера", 0),
        ("scheduled_timeout", [("id", "UUID", "PK"), ("assignment_id", "UUID", "FK"), ("attempt", "INT", ""),
                               ("fire_at", "TIMESTAMPTZ", ""), ("status", "TEXT", "CHECK")], "таймаути", 1),
    ]
    idy = ay + 40 + 18 - 5
    for name, cols, note, fk_row in right:
        h = table(s, rx, y, rw, name, cols, note=note)
        fy = y + 40 + ROW * fk_row + 13
        s.line([(rx, fy), (570, fy), (570, idy), (ax + aw, idy)], color=A, width=1.8)
        y += h + 22
    ob = [("id", "BIGSERIAL", "PK"), ("message_id", "UUID", "UQ"), ("correlation_id", "UUID", ""),
          ("exchange, routing_key", "TEXT", ""), ("payload", "JSONB", ""), ("created_at", "TIMESTAMPTZ", ""),
          ("published_at", "TIMESTAMPTZ", "")]
    y += 18
    h = table(s, rx, y, rw, "outbox", ob, "#ea580c", "#ffedd5", "інфраструктурна")
    y += h + 22
    table(s, rx, y, rw, "processed_message", [("message_id", "UUID", "PK"), ("processed_at", "TIMESTAMPTZ", "")],
          "#ea580c", "#ffedd5", "інфраструктурна")

    ty = py + ph + 46
    for i, ln in enumerate(["FK (→ assignment.id) — лише всередині БД assignment.",
                            "request_id і master_id — id чужих сервісів, без FK.",
                            "Стан ресурсу: none · requested · reserved · releasing · released.",
                            "Стан саги: PENDING · SLOT_RESERVED · ISSUED · ACCEPTED · CLOSED ·",
                            "COMPENSATING · FAILED · CANCELLED."]):
        s.text(ax, ty + i * 26, ln, size=16, color="#475569")
    return s
