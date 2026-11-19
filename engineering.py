"""Engineering helpers: units, scale, geometry and snapping to the vectors of a drawing."""
import math

import pymupdf

UNITS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8}
PT_MM = 25.4 / 72.0                     # one PDF point is this many millimetres on paper
RATIOS = [1, 2, 5, 10, 20, 25, 50, 75, 100, 125, 150, 200, 250, 500, 1000, 2000]


def fmt_len(mm, unit):
    v = mm / UNITS[unit]
    return f"{v:,.1f} {unit}" if unit == "mm" else f"{v:,.3f} {unit}" if abs(v) < 1 else f"{v:,.2f} {unit}"


def fmt_area(mm2, unit):
    v = mm2 / (UNITS[unit] ** 2)
    return f"{v:,.2f} {unit}²" if abs(v) >= 0.01 else f"{v:,.4f} {unit}²"


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def path_length(pts, closed=False):
    n = sum(dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
    if closed and len(pts) > 2:
        n += dist(pts[-1], pts[0])
    return n


def polygon_area(pts):
    s = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def centroid(pts):
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def ortho(p0, p1):
    """Constrain p1 so that the segment p0-p1 is horizontal, vertical or 45 degrees."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    ang = math.atan2(dy, dx)
    step = math.pi / 4
    ang = round(ang / step) * step
    d = math.hypot(dx, dy)
    return (p0[0] + d * math.cos(ang), p0[1] + d * math.sin(ang))


class SnapIndex:
    """End points and corners of the vector lines of one page (in view coordinates)."""
    CELL = 12.0
    MAX_POINTS = 400000

    def __init__(self, page):
        self.cells = {}
        self.count = 0
        try:
            drawings = page.get_drawings()
        except Exception:
            drawings = []
        rm = page.rotation_matrix
        for d in drawings:
            if self.count > self.MAX_POINTS:
                break
            for it in d.get("items", ()):
                k = it[0]
                if k == "l":
                    self._add(it[1], rm); self._add(it[2], rm)
                elif k == "c":
                    self._add(it[1], rm); self._add(it[4], rm)
                elif k == "re":
                    r = it[1]
                    for p in (r.tl, r.tr, r.bl, r.br):
                        self._add(p, rm)
                elif k == "qu":
                    q = it[1]
                    for p in (q.ul, q.ur, q.ll, q.lr):
                        self._add(p, rm)

    def _add(self, p, rm):
        q = pymupdf.Point(p) * rm
        self.cells.setdefault((int(q.x // self.CELL), int(q.y // self.CELL)), []).append((q.x, q.y))
        self.count += 1

    def nearest(self, x, y, radius):
        cx, cy = int(x // self.CELL), int(y // self.CELL)
        r = int(radius // self.CELL) + 1
        best, bd = None, radius * radius
        for i in range(cx - r, cx + r + 1):
            for j in range(cy - r, cy + r + 1):
                for px, py in self.cells.get((i, j), ()):
                    d = (px - x) ** 2 + (py - y) ** 2
                    if d <= bd:
                        best, bd = (px, py), d
        return best
