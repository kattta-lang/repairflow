from svglib import SVG, C


def build():
    s = SVG(1400, 980)

    # actors outside the network
    s.box(470, 14, 360, 62, "Користувачі · браузер", ["клієнт · майстер · диспетчер"], theme="actor")
    s.box(1140, 14, 240, 62, "Розробник", ["лише з 127.0.0.1"], theme="actor")

    # network boundary
    s.rect(16, 112, 1368, 852, "#94a3b8", "#ffffff", rx=16, width=2, dashed=True)
    s.text(36, 142, "Docker Compose · мережа «repairflow» (bridge)", size=17, weight=600, color="#475569")

    # gateway
    s.box(420, 166, 460, 96, "rf-frontend · nginx 1.27",
          ["фронтенд і API gateway · :80",
           "/api/<сервіс>/ → <сервіс>:8000 · correlation ID"], theme="gw", line_size=16)
    s.line([(650, 76), (650, 166)], color=C["http"])
    s.badge(650, 116, "host :8080")

    # services
    svc = [("Auth", "rf-auth", "спільна зона"), ("Заявки", "rf-requests", "Андрій"),
           ("Ресурси", "rf-resources", "Марія"), ("Призначення", "rf-assignment", "Катерина")]
    xs = [40, 300, 560, 820]
    dbs = ["auth", "requests", "resources", "assignment"]
    sy, sh, sw = 330, 104, 226
    # gateway → services bus
    s.line([(650, 262), (650, 290)], color=C["http"], end=False)
    s.line([(xs[0] + sw / 2, 290), (xs[3] + sw / 2, 290)], color=C["http"], end=False)
    for i, (title, cname, owner) in enumerate(svc):
        x = xs[i]
        cx = x + sw / 2
        s.line([(cx, 290), (cx, sy)], color=C["http"])
        s.label(cx + 8, 316, f"/api/{dbs[i]}/", size=14, anchor="start", mono=True)
        s.box(x, sy, sw, sh, title, [f"{cname} · FastAPI :8000", owner], theme="svc",
              title_size=21, line_size=16)
        # own database
        s.line([(x + 88, sy + sh), (x + 88, 500)], color=C["sql"])
        s.label(x + 96, 474, "SQL", size=14, anchor="start", color=C["sql"])
        s.box(x, 500, 175, 86, "PostgreSQL 16", [f"rf-{dbs[i]}-db", f"user {dbs[i]}_svc"],
              theme="db", title_size=18, line_size=15)
        # broker link
        bx = x + 205
        s.line([(bx, sy + sh), (bx, 650)], color=C["amqp"], start=True)
        s.label(bx - 6, 620, "AMQP", size=14, anchor="end", color=C["amqp"])

    # redis (assignment only)
    s.line([(1046, 420), (1112, 420), (1112, 500)], color=C["redis"])
    s.label(1060, 410, "таймери", size=14, anchor="start", color=C["redis"])
    s.box(1050, 500, 160, 86, "Redis 7", ["rf-redis", "лише з паролем"], theme="redis",
          title_size=18, line_size=15)

    # broker
    s.box(40, 650, 1006, 122, "rf-rabbitmq · RabbitMQ 3.13", [
        "exchanges: repairflow.events (topic) · repairflow.commands (direct) · repairflow.dlx (topic)",
        "черги: assignment.events · requests.events · resources.events · resources.commands · *.dead",
        "окремий користувач на кожен сервіс · панель керування → 127.0.0.1:15672",
    ], theme="mq", title_size=20, line_size=16)

    # init container
    s.box(40, 842, 330, 88, "rf-rabbitmq-init", ["одноразово: черги, прив'язки,", "користувачі та їхні права"],
          theme="init", dashed=True, title_size=18, line_size=15)
    s.line([(205, 842), (205, 772)], color=C["amqp"], dashed=True)
    s.label(213, 812, "management API", size=14, anchor="start", color=C["amqp"])

    # monitoring column
    s.box(1150, 166, 220, 96, "Grafana 11.4", ["rf-grafana · :3000", "дашборд «стан системи»"],
          theme="mon", title_size=19, line_size=15)
    s.line([(1260, 76), (1260, 166)], color=C["http"])
    s.badge(1260, 116, "127.0.0.1:3000")
    s.box(1150, 330, 220, 104, "Prometheus 3.0", ["rf-prometheus · :9090", "pull /metrics · кожні 15 с"],
          theme="mon", title_size=19, line_size=15)
    s.line([(1260, 262), (1260, 330)], color=C["metrics"])
    s.label(1268, 300, "PromQL", size=14, anchor="start", color=C["metrics"])
    s.line([(1150, 362), (1046, 362)], color=C["metrics"], dashed=True)
    s.label(1098, 352, "/metrics ×4", size=13, color=C["metrics"])
    s.line([(1300, 434), (1300, 710), (1046, 710)], color=C["metrics"], dashed=True)
    s.label(1180, 700, "/metrics :15692", size=14, color=C["metrics"])

    # legend
    lx, ly = 430, 846
    s.rect(lx - 18, ly - 26, 940, 104, "#e2e8f0", "#f8fafc", rx=10, width=1.5)
    s.legend_line(lx, ly, C["http"], False, "HTTP, JSON")
    s.legend_line(lx + 300, ly, C["sql"], False, "SQL — лише своя база")
    s.legend_line(lx + 620, ly, C["amqp"], False, "AMQP: події та команди", both=True)
    s.legend_line(lx, ly + 44, C["metrics"], True, "збір метрик (pull)")
    s.legend_line(lx + 300, ly + 44, C["redis"], False, "Redis")
    s.badge(lx + 660, ly + 44, ":порт")
    s.text(lx + 712, ly + 50, "опублікований на хості", size=16)
    return s
