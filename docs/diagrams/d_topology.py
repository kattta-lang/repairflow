from svglib import SVG, C


def build():
    s = SVG(1400, 1010)
    for x, t in [(40, "Видавці"), (400, "Exchanges"), (760, "Черги та прив'язки"), (1190, "Споживачі")]:
        s.text(x, 34, t, size=19, weight=700, color="#475569")

    # publishers: what each one publishes is listed inside the box
    s.box(40, 60, 270, 100, "Заявки", ["requests", "request.*"], theme="svc")
    s.box(40, 205, 270, 125, "Ресурси", ["resources", "slot.*, materials.*", "master.updated"], theme="svc")
    s.box(40, 560, 270, 130, "Призначення", ["assignment", "order.issued, assignment.*", "reserve.*, release.*"],
          theme="svc")

    # exchanges
    s.box(400, 170, 270, 96, "repairflow.events", ["topic · події"], theme="mq", title_size=19)
    s.box(400, 610, 270, 96, "repairflow.commands", ["direct · команди"], theme="mq", title_size=19)
    s.box(400, 860, 270, 86, "repairflow.dlx", ["topic · мертві"], theme="mq", title_size=19, dashed=True)

    # publisher → exchange
    s.line([(310, 110), (345, 110), (345, 192), (400, 192)], color=C["amqp"])
    s.line([(310, 228), (400, 228)], color=C["amqp"])
    s.line([(310, 600), (365, 600), (365, 252), (400, 252)], color=C["amqp"])
    s.line([(310, 655), (400, 655)], color=C["cmd"])

    # queues
    q1 = ["request.created", "request.cancelled", "slot.reserved", "slot.reservation_failed",
          "slot.released", "materials.reserved", "materials.reservation_failed", "materials.released",
          "master.updated"]
    q2 = ["order.issued", "assignment.accepted", "assignment.rejected", "assignment.expired",
          "assignment.failed"]
    q3 = ["reserve.slot", "reserve.materials", "release.slot", "release.materials"]
    s.box(760, 56, 360, 258, "assignment.events", q1, theme="plain", title_size=18, line_size=15,
          mono_lines=True, align="left")
    s.box(760, 334, 360, 160, "requests.events", q2, theme="plain", title_size=18, line_size=15,
          mono_lines=True, align="left")
    s.box(760, 514, 360, 64, "resources.events", ["request.closed"], theme="plain", title_size=18, line_size=15,
          mono_lines=True, align="left")
    s.box(760, 598, 360, 130, "resources.commands", q3, theme="plain", title_size=18, line_size=15,
          mono_lines=True, align="left")

    # exchange → queues
    s.line([(670, 200), (715, 200), (715, 185), (760, 185)], color=C["amqp"])
    s.line([(670, 236), (715, 236), (715, 414), (760, 414)], color=C["amqp"])
    s.line([(715, 414), (715, 546), (760, 546)], color=C["amqp"])
    s.line([(670, 655), (715, 655), (715, 663), (760, 663)], color=C["cmd"])

    # dead letter queues
    dq = ["assignment.events.dead", "requests.events.dead", "resources.events.dead", "resources.commands.dead"]
    for i, name in enumerate(dq):
        s.box(760, 780 + i * 56, 360, 44, name, [], theme="plain", title_size=16)
    for i in range(4):
        s.line([(670, 903), (760, 802 + i * 56)], color=C["muted"])
    # queues → dlx (reject without requeue)
    s.line([(1150, 300), (1150, 755), (600, 755), (600, 860)], color=C["muted"], dashed=True)
    for yy in (300, 480, 565, 715):
        s.line([(1120, yy), (1150, yy)], color=C["muted"], dashed=True, end=False)
    s.label(925, 759, "reject без повернення → x-dead-letter-exchange", size=14, color="#64748b")

    # consumers
    s.box(1190, 145, 180, 80, "Призначення", ["читає лише свою"], theme="svc", title_size=18, line_size=14)
    s.box(1190, 374, 180, 80, "Заявки", ["читає лише свою"], theme="svc", title_size=18, line_size=14)
    s.box(1190, 555, 180, 110, "Ресурси", ["читає лише свої"], theme="svc", title_size=18, line_size=14)
    s.box(1190, 780, 180, 212, "Ручний розбір", ["панель RabbitMQ,", "заголовок x-death"], theme="actor",
          title_size=18, line_size=14)
    s.line([(1120, 185), (1190, 185)], color=C["amqp"])
    s.line([(1120, 414), (1190, 414)], color=C["amqp"])
    s.line([(1120, 546), (1155, 546), (1155, 585), (1190, 585)], color=C["amqp"])
    s.line([(1120, 663), (1155, 663), (1155, 635), (1190, 635)], color=C["cmd"])
    for i in range(4):
        s.line([(1120, 802 + i * 56), (1190, 802 + i * 56)], color=C["muted"])
    return s
