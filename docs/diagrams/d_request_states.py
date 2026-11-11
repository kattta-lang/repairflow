from svglib import SVG, C

OK, BAD, CMP, HTTP = C["ok"], C["fail"], C["amqp"], C["http"]


def build():
    s = SVG(1400, 640)
    W, H = 250, 80
    NEW = (130, 110)
    ASG = (560, 110)
    INP = (990, 110)
    CLO = (990, 440)
    CAN = (560, 440)

    s.raw('<circle cx="50" cy="150" r="13" fill="#0f172a"/>')
    s.line([(63, 150), (NEW[0], 150)], color=HTTP)
    s.label(20, 100, "POST /requests", size=13, anchor="start", mono=True)

    s.box(*NEW, W, H, "new · нова", ["йде підбір майстра"], theme="svc", title_size=20, line_size=14)
    s.box(*ASG, W, H, "assigned · призначена", ["наряд видано"], theme="svc", title_size=19, line_size=14)
    s.box(*INP, W, H, "in_progress · в роботі", ["майстер прийняв"], theme="svc", title_size=19, line_size=14)
    s.box(*CLO, W, H, "closed · закрита", ["робота виконана"], theme="term", double=True, title_size=20,
          line_size=14)
    s.box(*CAN, W, H, "cancelled · скасована", ["клієнт або диспетчер"], theme="plain", double=True,
          title_size=19, line_size=14)

    # forward
    s.line([(NEW[0] + W, 135), (ASG[0], 135)], color=OK)
    s.label((NEW[0] + W + ASG[0]) / 2, 123, "order.issued", size=13, mono=True, color=OK)
    s.line([(ASG[0] + W, 135), (INP[0], 135)], color=OK)
    s.label((ASG[0] + W + INP[0]) / 2, 123, "assignment.accepted", size=13, mono=True, color=OK)
    s.line([(INP[0] + 125, INP[1] + H), (INP[0] + 125, CLO[1])], color=HTTP)
    s.label(INP[0] + 133, 300, "POST /close", size=13, anchor="start", mono=True)
    s.label(INP[0] + 133, 320, "лише майстер заявки", size=13, anchor="start")

    # back to new
    s.line([(ASG[0], 170), (NEW[0] + W, 170)], color=CMP)
    s.label((NEW[0] + W + ASG[0]) / 2, 214, "assignment.rejected / expired", size=13, mono=True, color=CMP)

    # escalation loop on new
    s.path(f"M{NEW[0] + 70},{NEW[1]} C{NEW[0] + 70},{NEW[1] - 70} {NEW[0] + 180},{NEW[1] - 70} {NEW[0] + 180},{NEW[1]}",
           color=BAD)
    s.label(NEW[0] + 125, NEW[1] - 62, "assignment.failed → escalated = true", size=13, color=BAD)

    # cancellation
    s.line([(NEW[0] + 125, NEW[1] + H), (NEW[0] + 125, 480), (CAN[0], 480)], color=HTTP, dashed=True)
    s.line([(ASG[0] + 125, ASG[1] + H), (ASG[0] + 125, CAN[1])], color=HTTP, dashed=True)
    s.label(ASG[0] + 133, 300, "POST /cancel", size=13, anchor="start", mono=True)
    s.label(ASG[0] + 133, 320, "клієнт-власник або диспетчер", size=13, anchor="start")
    s.line([(INP[0] + 40, INP[1] + H), (INP[0] + 40, 400), (ASG[0] + 200, 400), (ASG[0] + 200, CAN[1])],
           color=HTTP, dashed=True)
    s.label(INP[0] + 32, 390, "лише диспетчер", size=13, anchor="end")
    s.label(NEW[0] + 133, 470, "POST /cancel", size=13, anchor="start", mono=True)

    s.text(40, 590, "Події Призначення застосовуються лише з attempt ≥ поточного; у межах спроби статус рухається тільки "
           "вперед.", size=14, color="#475569")
    s.text(40, 614, "Подвійна рамка — термінальний статус: подальші події записуються в історію й нічого не змінюють.",
           size=14, color="#475569")
    return s
