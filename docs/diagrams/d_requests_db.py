from svglib import SVG, C
from d_db import table, ROW


def build():
    s = SVG(1120, 900)
    A = "#2563eb"
    cols = [
        ("id", "UUID", "PK"), ("client_id", "UUID", ""), ("correlation_id", "UUID", ""),
        ("work_type, urgency", "TEXT", "CHECK"), ("district", "TEXT", "CHECK"),
        ("address, address_key", "TEXT", ""), ("description", "TEXT", ""),
        ("contact_name, contact_phone", "TEXT", "PII"), ("preferred_from / _to", "TIMESTAMPTZ", ""),
        ("status", "TEXT", "CHECK"), ("escalated, escalation_reason", "", ""),
        ("assignment_id", "UUID", ""), ("attempt", "INT", ""),
        ("master_id, master_name, master_phone", "", ""), ("slot_from / _to", "TIMESTAMPTZ", ""),
        ("cancelled_by", "TEXT", "CHECK"), ("created_at, updated_at, closed_at", "", ""),
    ]
    ax, ay, aw = 40, 20, 520
    ah = table(s, ax, ay, aw, "request", cols, A, "#dbeafe", "заявка")

    rx, rw = 620, 460
    hist = [("id", "BIGSERIAL", "PK"), ("request_id", "UUID", "FK"), ("from_status, to_status", "TEXT", ""),
            ("reason", "TEXT", ""), ("actor, actor_id", "", ""), ("message_id", "UUID", ""),
            ("correlation_id", "UUID", ""), ("detail", "JSONB", ""), ("created_at", "TIMESTAMPTZ", "")]
    hh = table(s, rx, 20, rw, "request_history", hist, note="лише додавання")
    idy = ay + 40 + 18 - 5
    fy = 20 + 40 + ROW * 1 + 13
    s.line([(rx, fy), (590, fy), (590, idy), (ax + aw, idy)], color=A, width=1.8)

    norm = [("work_type", "TEXT", "PK"), ("reaction_minutes", "INT", ""), ("completion_minutes", "INT", "")]
    ny = 20 + hh + 30
    nh = table(s, rx, ny, rw, "work_type_norm", norm, "#94a3b8", "#f1f5f9", "ПЗ4, необов'язково")

    oy = ny + nh + 30
    ob = [("message_id", "UUID", "UQ"), ("correlation_id", "UUID", ""), ("exchange, routing_key", "TEXT", ""),
          ("payload", "JSONB", ""), ("published_at", "TIMESTAMPTZ", "")]
    oh = table(s, rx, oy, rw, "outbox", ob, "#ea580c", "#ffedd5", "інфраструктурна")
    table(s, rx, oy + oh + 22, rw, "processed_message", [("message_id", "UUID", "PK"),
                                                         ("processed_at", "TIMESTAMPTZ", "")],
          "#ea580c", "#ffedd5", "інфраструктурна")

    ty = ay + ah + 44
    for i, ln in enumerate(["client_id, assignment_id, master_id — id чужих сервісів, без FK.",
                            "master_name, master_phone — копія з order.issued.",
                            "PII — персональні дані клієнта, нікуди не передаються.",
                            "Статус: new · assigned · in_progress · closed · cancelled."]):
        s.text(ax, ty + i * 26, ln, size=16, color="#475569")
    return s
