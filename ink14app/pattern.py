"""Physical millimetre coordinates shared by preview and GDI."""
from html import escape

PAPER = {"A4": (210, 297), "Letter": (215.9, 279.4)}
COLORS = dict(K="#000000", C="#00ffff", M="#ff00ff", Y="#ffff00")


def marks(size):
    scale = 1 if size == "small" else 1.4
    for column, color in enumerate(COLORS.values()):
        for x, y, w, h in [(0, 0, 10, .25), (0, 1.5, 4, .25),
                           (5, 1.5, 5, .25), (0, 3, 2, 1),
                           (3, 3, 2, 1), (8, 3, 2, 1), (0, 5.5, 10, .3)]:
            yield 16 + (column * 14 + x) * scale, 24 + y * scale, w * scale, h * scale, color


def caption(date, cycle):
    return f"INK / 14    {date}    {cycle[:8]}"


def svg(paper, size, date, cycle):
    w, h = PAPER[paper]
    rects = "".join(f'<rect x="{x:g}" y="{y:g}" width="{a:g}" height="{b:g}" fill="{c}"/>'
                    for x, y, a, b, c in marks(size))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:g}mm" height="{h:g}mm" '
            f'viewBox="0 0 {w:g} {h:g}"><rect width="100%" height="100%" fill="white"/>'
            '<text x="16" y="20" font-family="sans-serif" font-size="2.6">'
            f'{escape(caption(date, cycle))}</text>{rects}</svg>')
