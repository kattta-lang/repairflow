from svglib import SVG, C

OK, BAD, CMP, HTTP = C["ok"], C["fail"], C["amqp"], C["http"]


def build():
    s = SVG(1400, 760)
    W, H = 230, 70
    P = (130, 120)      # PENDING
    SR = (480, 120)     # SLOT_RESERVED
    IS = (830, 120)     # ISSUED
    AC = (1150, 120)    # ACCEPTED
    CL = (1150, 6)      # CLOSED
    CO = (560, 400)     # COMPENSATING
    FA = (130, 600)     # FAILED
    CA = (1150, 600)    # CANCELLED

    # start
    s.raw('<circle cx="50" cy="155" r="13" fill="#0f172a"/>')
    s.line([(63, 155), (P[0], 155)], color=HTTP)
    s.label(20, 108, "request.created", size=13, anchor="start", mono=True)

    s.box(*P, W, H, "PENDING", ["кандидатів відібрано"], theme="svc", title_size=19, line_size=14)
    s.box(*SR, W, H, "SLOT_RESERVED", ["час заброньовано"], theme="svc", title_size=19, line_size=14)
    s.box(*IS, W, H, "ISSUED", ["наряд видано, таймер"], theme="svc", title_size=19, line_size=14)
    s.box(*AC, 220, H, "ACCEPTED", ["робота триває"], theme="svc", title_size=19, line_size=14)
    s.box(*CL, 220, 60, "CLOSED", ["роботу завершено"], theme="term", double=True, title_size=19, line_size=14)
    s.box(*CO, 290, 80, "COMPENSATING", ["звільнення резервів"], theme="mq", title_size=19, line_size=14)
    s.box(*FA, W, H, "FAILED", ["черга диспетчера"], theme="bad", double=True, title_size=19, line_size=14)
    s.box(*CA, 220, H, "CANCELLED", ["ресурси звільнено"], theme="plain", double=True, title_size=19, line_size=14)

    # happy path
    s.line([(P[0] + W, 140), (SR[0], 140)], color=OK)
    s.label((P[0] + W + SR[0]) / 2, 128, "slot.reserved", size=13, mono=True, color=OK)
    s.line([(SR[0] + W, 140), (IS[0], 140)], color=OK)
    s.label((SR[0] + W + IS[0]) / 2, 128, "materials.reserved", size=13, mono=True, color=OK)
    s.line([(IS[0] + W, 140), (AC[0], 140)], color=OK)
    s.label((IS[0] + W + AC[0]) / 2, 128, "майстер прийняв", size=13, color=OK)
    s.line([(AC[0] + 110, AC[1]), (AC[0] + 110, CL[1] + 60)], color=OK)
    s.label(AC[0] + 100, 98, "request.closed", size=13, anchor="end", mono=True, color=OK)


    # PENDING → FAILED
    s.line([(P[0] + 60, P[1] + H), (P[0] + 60, FA[1])], color=BAD)
    s.label(P[0] + 52, 330, "немає кандидатів", size=13, anchor="end", color=BAD)
    s.label(P[0] + 52, 350, "чи вільного часу", size=13, anchor="end", color=BAD)

    # FAILED → PENDING (manual)
    s.line([(P[0] + 170, FA[1]), (P[0] + 170, P[1] + H)], color=HTTP, dashed=True)
    s.label(P[0] + 178, 540, "диспетчер призначив", size=13, anchor="start", color=HTTP)
    s.label(P[0] + 178, 560, "вручну", size=13, anchor="start", color=HTTP)

    # SLOT_RESERVED → COMPENSATING
    s.line([(SR[0] + 120, SR[1] + H), (SR[0] + 120, CO[1])], color=CMP)
    s.label(SR[0] + 128, 270, "materials.reservation_failed", size=13, anchor="start", mono=True, color=CMP)
    # ISSUED → COMPENSATING
    s.line([(IS[0] + 80, IS[1] + H), (IS[0] + 80, 300), (CO[0] + 250, 300), (CO[0] + 250, CO[1])], color=CMP)
    s.label(IS[0] + 88, 250, "відмова / таймаут / перепризначення", size=13, anchor="start", color=CMP)
    # ACCEPTED → COMPENSATING (cancel)
    s.line([(AC[0] + 110, AC[1] + H), (AC[0] + 110, 440), (CO[0] + 290, 440)], color=HTTP, dashed=True)
    s.label(AC[0] + 118, 320, "request.cancelled", size=13, anchor="start", mono=True, color=HTTP)

    # COMPENSATING → PENDING / FAILED / CANCELLED
    s.line([(CO[0], CO[1] + 25), (420, CO[1] + 25), (420, P[1] + 55), (P[0] + W, P[1] + 55)], color=CMP)
    s.label(430, CO[1] + 55, "усе звільнено:", size=13, anchor="start", color=CMP)
    s.label(430, CO[1] + 75, "retry, reassign", size=13, anchor="start", color=CMP)
    s.line([(CO[0] + 60, CO[1] + 80), (CO[0] + 60, FA[1] + 35), (FA[0] + W, FA[1] + 35)], color=BAD)
    s.label(CO[0] + 52, FA[1] + 25, "усе звільнено, fail", size=13, anchor="end", color=BAD)
    s.line([(CO[0] + 230, CO[1] + 80), (CO[0] + 230, CA[1] + 35), (CA[0], CA[1] + 35)], color=HTTP)
    s.label(CO[0] + 238, CA[1] + 25, "усе звільнено, cancel", size=13, anchor="start", color=HTTP)

    # notes
    s.rect(880, 326, 360, 70, "#e2e8f0", "#f8fafc", rx=8, width=1.2)
    s.text(895, 354, "request.cancelled — з будь-якого", size=14, color="#475569")
    s.text(895, 376, "нетермінального стану, не лише з ACCEPTED", size=14, color="#475569")
    s.text(40, 730, "Подвійна рамка — термінальний стан. FAILED завершує автоматичний підбір; "
           "з нього виводить лише диспетчер.", size=14, color="#475569")
    return s
