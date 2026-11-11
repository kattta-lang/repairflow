from svglib import SVG, C

G, O, S = C["ok"], C["amqp"], C["http"]


def build():
    s = SVG(1400, 760)
    heads = [(40, "1 · паралельний старт"), (420, "2 · після healthy"), (780, "3 · прикладні сервіси"),
             (1160, "4 · шлюз")]
    for x, t in heads:
        s.text(x, 32, t, size=19, weight=700, color="#475569")

    W, H = 250, 64
    rows = {"auth": 60, "requests": 145, "resources": 230, "assignment": 315}
    for n, y in rows.items():
        s.box(40, y, W, H, f"{n}-db", ["PostgreSQL · pg_isready"], theme="db", title_size=17, line_size=14)
        s.box(780, y, W, H, n, ["GET /health"], theme="svc", title_size=17, line_size=14)
        s.line([(290, y + 24), (780, y + 24)], color=G)
    s.label(535, 84, "service_healthy", size=14, color=G, mono=True)

    s.box(40, 420, W, H, "redis", ["redis-cli ping"], theme="redis", title_size=17, line_size=14)
    s.line([(290, 452), (905, 452), (905, 379)], color=G)
    s.label(500, 444, "service_healthy (лише assignment)", size=14, color=G, mono=True)

    s.box(40, 540, W, H, "rabbitmq", ["check_running"], theme="mq", title_size=17, line_size=14)
    s.box(420, 540, 270, H, "rabbitmq-init", ["топологія, користувачі"], theme="init", dashed=True,
          title_size=17, line_size=14)
    s.line([(290, 572), (420, 572)], color=G)
    s.label(355, 562, "healthy", size=14, color=G, mono=True)
    # init → every service
    s.line([(690, 572), (750, 572), (750, 108)], color=O, end=False)
    for y in rows.values():
        s.line([(750, y + 48), (780, y + 48)], color=O)
    s.label(760, 520, "service_completed_successfully", size=14, color=O, mono=True, anchor="end")

    s.box(40, 650, W, H, "prometheus", ["GET /-/ready"], theme="mon", title_size=17, line_size=14)
    s.box(420, 650, 270, H, "grafana", ["GET /api/health"], theme="mon", title_size=17, line_size=14)
    s.line([(290, 682), (420, 682)], color=G)

    s.box(1160, 180, 210, 90, "frontend", ["nginx · GET /"], theme="gw", title_size=18, line_size=14)
    for y in rows.values():
        s.line([(1030, y + 32), (1095, y + 32), (1095, 225), (1160, 225)], color=S, end=False)
    s.line([(1095, 225), (1160, 225)], color=S)
    s.label(1265, 298, "service_started", size=14, color=S, mono=True)

    # legend
    s.rect(780, 560, 590, 150, "#e2e8f0", "#f8fafc", rx=10, width=1.5)
    s.legend_line(800, 595, G, False, "чекати, поки залежність стане healthy", size=15)
    s.legend_line(800, 635, O, False, "чекати успішного завершення (код 0)", size=15)
    s.legend_line(800, 675, S, False, "чекати лише запуску контейнера", size=15)
    return s
