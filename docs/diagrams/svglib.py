"""Tiny SVG builder for report diagrams (boxes, polylines with arrows, labels)."""
from html import escape

FONT = "'Segoe UI', 'Helvetica Neue', Arial, sans-serif"
MONO = "Consolas, 'Cascadia Mono', monospace"

THEMES = {
    "svc":   {"stroke": "#2563eb", "fill": "#eff6ff", "title": "#1e3a8a"},
    "db":    {"stroke": "#059669", "fill": "#ecfdf5", "title": "#064e3b"},
    "mq":    {"stroke": "#ea580c", "fill": "#fff7ed", "title": "#7c2d12"},
    "mon":   {"stroke": "#7c3aed", "fill": "#f5f3ff", "title": "#4c1d95"},
    "gw":    {"stroke": "#334155", "fill": "#f1f5f9", "title": "#0f172a"},
    "redis": {"stroke": "#dc2626", "fill": "#fef2f2", "title": "#7f1d1d"},
    "actor": {"stroke": "#64748b", "fill": "#ffffff", "title": "#0f172a"},
    "init":  {"stroke": "#ea580c", "fill": "#ffffff", "title": "#7c2d12"},
    "plain": {"stroke": "#94a3b8", "fill": "#ffffff", "title": "#0f172a"},
    "term":  {"stroke": "#0f766e", "fill": "#f0fdfa", "title": "#134e4a"},
    "bad":   {"stroke": "#b91c1c", "fill": "#fef2f2", "title": "#7f1d1d"},
}

C = {
    "http": "#475569", "sql": "#059669", "amqp": "#ea580c", "cmd": "#2563eb",
    "metrics": "#7c3aed", "redis": "#dc2626", "muted": "#94a3b8", "text": "#334155",
    "ok": "#059669", "fail": "#b91c1c",
}


class SVG:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.parts = []
        self.markers = set()

    # ── primitives ──────────────────────────────────────────────────────────
    def raw(self, s):
        self.parts.append(s)

    def text(self, x, y, s, size=16, weight=400, color=C["text"], anchor="start",
             italic=False, mono=False):
        style = "font-style:italic;" if italic else ""
        fam = MONO if mono else FONT
        self.parts.append(
            f'<text x="{x}" y="{y}" font-family="{fam}" font-size="{size}" font-weight="{weight}" '
            f'fill="{color}" text-anchor="{anchor}" style="{style}">{escape(s)}</text>')

    def rect(self, x, y, w, h, stroke, fill, rx=10, width=2, dashed=False):
        dash = ' stroke-dasharray="8 6"' if dashed else ""
        self.parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="{width}"{dash}/>')

    def box(self, x, y, w, h, title, lines=(), theme="svc", title_size=20, line_size=16,
            dashed=False, double=False, mono_lines=False, align="center", rx=10):
        t = THEMES[theme]
        self.rect(x, y, w, h, t["stroke"], t["fill"], rx=rx, dashed=dashed)
        if double:
            self.rect(x + 5, y + 5, w - 10, h - 10, t["stroke"], "none", rx=max(rx - 4, 2), width=1.5)
        n = len(lines)
        block = title_size + n * (line_size + 6)
        cy = y + (h - block) / 2 + title_size * 0.85
        ax = x + w / 2 if align == "center" else x + 14
        anchor = "middle" if align == "center" else "start"
        self.text(ax, cy, title, size=title_size, weight=600, color=t["title"], anchor=anchor)
        for i, ln in enumerate(lines):
            self.text(ax, cy + (i + 1) * (line_size + 6), ln, size=line_size, color=C["text"],
                      anchor=anchor, mono=mono_lines)

    def _marker(self, color):
        mid = "m" + color.strip("#")
        if mid not in self.markers:
            self.markers.add(mid)
            self.parts.insert(0,
                f'<defs><marker id="{mid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="11" '
                f'markerHeight="11" markerUnits="userSpaceOnUse" orient="auto-start-reverse">'
                f'<path d="M0,0 L10,5 L0,10 z" fill="{color}"/></marker></defs>')
        return mid

    def line(self, pts, color=C["http"], width=2.2, dashed=False, end=True, start=False):
        mid = self._marker(color)
        d = " ".join(f"{x},{y}" for x, y in pts)
        dash = ' stroke-dasharray="7 5"' if dashed else ""
        me = f' marker-end="url(#{mid})"' if end else ""
        ms = f' marker-start="url(#{mid})"' if start else ""
        self.parts.append(
            f'<polyline points="{d}" fill="none" stroke="{color}" stroke-width="{width}" '
            f'stroke-linejoin="round"{dash}{me}{ms}/>')

    def path(self, d, color=C["http"], width=2.2, dashed=False, end=True):
        mid = self._marker(color)
        dash = ' stroke-dasharray="7 5"' if dashed else ""
        me = f' marker-end="url(#{mid})"' if end else ""
        self.parts.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"{dash}{me}/>')

    def label(self, x, y, s, size=15, color=C["text"], anchor="middle", bg="#ffffff",
              weight=400, mono=False, pad=5):
        cw = 0.53 if not mono else 0.6
        w = len(s) * size * cw + pad * 2
        if anchor == "middle":
            rx = x - w / 2
        elif anchor == "start":
            rx = x - pad
        else:
            rx = x - w + pad
        if bg:
            self.parts.append(
                f'<rect x="{rx:.1f}" y="{y - size * 0.95:.1f}" width="{w:.1f}" height="{size * 1.35:.1f}" '
                f'rx="4" fill="{bg}" opacity="0.94"/>')
        self.text(x, y, s, size=size, color=color, anchor=anchor, weight=weight, mono=mono)

    def badge(self, x, y, s, size=15, stroke="#334155", fill="#ffffff", color="#0f172a"):
        w = len(s) * size * 0.55 + 18
        self.rect(x - w / 2, y - size, w, size * 1.7, stroke, fill, rx=size * 0.85, width=1.8)
        self.text(x, y + size * 0.3, s, size=size, weight=600, color=color, anchor="middle", mono=True)

    def legend_line(self, x, y, color, dashed, s, size=16, both=False):
        self.line([(x, y), (x + 46, y)], color=color, dashed=dashed, start=both)
        self.text(x + 58, y + size * 0.35, s, size=size)

    # ── output ──────────────────────────────────────────────────────────────
    def svg(self):
        body = "\n".join(self.parts)
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
                f'viewBox="0 0 {self.w} {self.h}">'
                f'<rect width="100%" height="100%" fill="#ffffff"/>\n{body}\n</svg>')

    def html(self):
        return ('<!doctype html><html><head><meta charset="utf-8"></head>'
                '<body style="margin:0;background:#fff">' + self.svg() + '</body></html>')
