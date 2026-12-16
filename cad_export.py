"""PDF pages to an AutoCAD drawing (DXF): lines, curves, fills, text and pictures, on their CAD layers,
at real size when the page has a scale."""
import math
import os
import re

import ezdxf
import pymupdf
from ezdxf.lldxf.const import VALID_DXF_LINEWEIGHTS

PT_MM = 25.4 / 72
CURVE_STEPS = 12          # straight pieces per Bézier curve


def _layer(doc, name):
    name = re.sub(r'[<>/\\":;?*|=`]', "_", (name or "0").strip()) or "0"
    if name not in doc.layers:
        doc.layers.add(name)
    return name


def _rgb(c):
    if not c:
        return None
    if len(c) == 1:
        c = (c[0],) * 3
    return ezdxf.colors.rgb2int(tuple(max(0, min(255, round(v * 255))) for v in c[:3]))


def _weight(width_mm):
    return min(VALID_DXF_LINEWEIGHTS, key=lambda w: abs(w - width_mm * 100))


def _bezier(a, b, c, d):
    out = []
    for i in range(1, CURVE_STEPS + 1):
        t = i / CURVE_STEPS
        u = 1 - t
        out.append(a * (u ** 3) + b * (3 * u * u * t) + c * (3 * u * t * t) + d * (t ** 3))
    return out


def _subpaths(items):
    """Drawing items -> lists of points (each list one connected run)."""
    runs, cur = [], []
    for it in items:
        op = it[0]
        if op == "re":
            if cur:
                runs.append(cur)
                cur = []
            r = it[1]
            runs.append([r.tl, r.tr, r.br, r.bl, r.tl])
            continue
        if op == "qu":
            if cur:
                runs.append(cur)
                cur = []
            q = it[1]
            runs.append([q.ul, q.ur, q.lr, q.ll, q.ul])
            continue
        start = it[1]
        if not cur or abs(cur[-1] - start) > 1e-3:
            if cur:
                runs.append(cur)
            cur = [start]
        if op == "l":
            cur.append(it[2])
        elif op == "c":
            cur += _bezier(it[1], it[2], it[3], it[4])
    if cur:
        runs.append(cur)
    return [r for r in runs if len(r) > 1]


def export_dxf(doc, pages, path, mm_per_pt):
    """pages: page numbers. mm_per_pt(page) -> real millimetres per PDF point (paper size if no scale).
    Pages are placed side by side. Returns counts of what was written."""
    dxf = ezdxf.new("R2010", setup=True)
    dxf.header["$INSUNITS"] = 4          # millimetres
    msp = dxf.modelspace()
    n = {"lines": 0, "texts": 0, "fills": 0, "pictures": 0}
    folder = None
    x_off = 0.0
    for pno in pages:
        pg = doc[pno]
        k = mm_per_pt(pno)
        rm = pg.rotation_matrix
        H = pg.rect.height                # rotated (as seen) page height
        W = pg.rect.width

        def P(p):
            q = pymupdf.Point(p) * rm
            return (x_off + q.x * k, (H - q.y) * k)

        for d in pg.get_drawings():
            lay = _layer(dxf, d.get("layer"))
            runs = _subpaths(d["items"])
            stroke, fill = d.get("color"), d.get("fill")
            if fill is not None and d.get("type") in ("f", "fs"):
                closed = [r for r in runs if len(r) > 2]
                if closed:
                    h = msp.add_hatch(dxfattribs={"layer": lay})
                    h.rgb = ezdxf.colors.int2rgb(_rgb(fill))
                    for r in closed:
                        h.paths.add_polyline_path([P(q) for q in r], is_closed=True)
                    n["fills"] += 1
            if stroke is not None and d.get("type") in ("s", "fs"):
                attrs = {"layer": lay, "true_color": _rgb(stroke),
                         "lineweight": _weight((d.get("width") or 0) * PT_MM)}     # pen width on paper
                if d.get("dashes") and not d["dashes"].startswith("[]"):
                    attrs["linetype"] = "DASHED"
                for r in runs:
                    pts = [P(q) for q in r]
                    if len(pts) == 2:
                        msp.add_line(pts[0], pts[1], dxfattribs=attrs)
                    else:
                        closed = abs(r[0] - r[-1]) < 1e-3
                        msp.add_lwpolyline(pts[:-1] if closed else pts, close=closed, dxfattribs=attrs)
                    n["lines"] += 1
        for sp in pg.get_texttrace():
            text = "".join(chr(c[0]) for c in sp["chars"]).strip()
            if not text or sp.get("opacity", 1) == 0 or not sp["chars"]:
                continue
            o = pymupdf.Point(sp["chars"][0][2]) * rm
            dx, dy = sp["dir"]
            dv = pymupdf.Point(dx, dy) * rm - pymupdf.Point(0, 0) * rm
            ang = -math.degrees(math.atan2(dv.y, dv.x))
            col = sp.get("color") or (0, 0, 0)
            msp.add_text(text, height=sp["size"] * 0.7 * k, rotation=ang,
                         dxfattribs={"layer": _layer(dxf, sp.get("layer") or "TEXT"), "true_color": _rgb(col),
                                     "insert": (x_off + o.x * k, (H - o.y) * k)})
            n["texts"] += 1
        for info in pg.get_image_info(xrefs=True):
            x = info.get("xref")
            if not x:
                continue
            try:
                pix = pymupdf.Pixmap(doc, x)
                if pix.n - pix.alpha not in (1, 3):
                    pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                if folder is None:
                    folder = os.path.splitext(path)[0] + "_images"
                    os.makedirs(folder, exist_ok=True)
                f = os.path.join(folder, f"p{pno + 1}_{x}.png")
                pix.save(f)
                r = (pymupdf.Rect(info["bbox"]) * rm).normalize()
                idef = dxf.add_image_def(filename=f, size_in_pixel=(pix.width, pix.height))
                msp.add_image(idef, insert=(x_off + r.x0 * k, (H - r.y1) * k), size_in_units=(r.width * k, r.height * k))
                n["pictures"] += 1
            except Exception:
                continue
        # page border, so each sheet shows where it sits
        msp.add_lwpolyline([(x_off, 0), (x_off + W * k, 0), (x_off + W * k, H * k), (x_off, H * k)], close=True,
                           dxfattribs={"layer": _layer(dxf, "PDF-PAGE"), "color": 8})
        x_off += W * k * 1.1
    dxf.saveas(path)
    return n
