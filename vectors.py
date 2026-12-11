"""Objects inside the page content: vector paths (lines of a drawing), images and text runs,
with the layer (CAD layer / PDF optional content) each belongs to.

The page's content streams are read operator by operator, so single lines can be selected and deleted exactly,
images can be moved / resized, and everything on a layer can be removed - without touching anything else."""
import re

import pymupdf

PAINT = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"}
PATH_OPS = {b"m", b"l", b"c", b"v", b"y", b"h", b"re"}
TEXT_SHOW = {b"Tj", b"TJ", b"'", b'"'}
_DELIM = b"()<>[]{}/%"
_WS = b" \t\r\n\f\x00"
_TOKEN = re.compile(rb"[^\s()<>\[\]{}/%]+")
_NUM = re.compile(rb"^[+-]?(\d+\.?\d*|\.\d+)$")


# --------------------------------------------------------------------------
# tokenizer
# --------------------------------------------------------------------------
def tokenize(data):
    """Yields (kind, value, start, end). kind: num, name, str, arr_open, arr_close, dict, op."""
    i, n = 0, len(data)
    while i < n:
        c = data[i]
        if c in _WS:
            i += 1
            continue
        if c == 0x25:                                   # % comment
            j = data.find(b"\n", i)
            i = n if j < 0 else j + 1
            continue
        if c == 0x28:                                   # ( literal string )
            j, depth = i + 1, 1
            while j < n and depth:
                ch = data[j]
                if ch == 0x5C:
                    j += 2
                    continue
                if ch == 0x28:
                    depth += 1
                elif ch == 0x29:
                    depth -= 1
                j += 1
            yield ("str", None, i, j)
            i = j
            continue
        if c == 0x3C:                                   # < hex >  or  << dict >>
            if data[i + 1:i + 2] == b"<":
                j, depth = i + 2, 1
                while j < n and depth:
                    if data[j:j + 2] == b"<<":
                        depth += 1
                        j += 2
                    elif data[j:j + 2] == b">>":
                        depth -= 1
                        j += 2
                    elif data[j] == 0x28:                # strings inside dicts
                        k, d2 = j + 1, 1
                        while k < n and d2:
                            if data[k] == 0x5C:
                                k += 2
                                continue
                            d2 += (data[k] == 0x28) - (data[k] == 0x29)
                            k += 1
                        j = k
                    else:
                        j += 1
                yield ("dict", data[i:j], i, j)
                i = j
            else:
                j = data.find(b">", i)
                j = n if j < 0 else j + 1
                yield ("str", None, i, j)
                i = j
            continue
        if c == 0x5B:
            yield ("arr_open", None, i, i + 1)
            i += 1
            continue
        if c == 0x5D:
            yield ("arr_close", None, i, i + 1)
            i += 1
            continue
        if c in (0x7B, 0x7D, 0x3E, 0x29):
            i += 1
            continue
        if c == 0x2F:                                   # /name
            m = _TOKEN.match(data, i + 1)
            j = m.end() if m else i + 1
            yield ("name", data[i + 1:j], i, j)
            i = j
            continue
        m = _TOKEN.match(data, i)
        if not m:
            i += 1
            continue
        tok = m.group()
        j = m.end()
        if _NUM.match(tok):
            yield ("num", float(tok), i, j)
        else:
            yield ("op", tok, i, j)
            if tok == b"ID":                            # inline image data: skip to EI
                k = j
                while True:
                    k = data.find(b"EI", k + 1)
                    if k < 0 or (data[k - 1] in _WS and (k + 2 >= n or data[k + 2] in _WS)):
                        break
                j = n if k < 0 else k + 2
        i = j


# --------------------------------------------------------------------------
# walking the content
# --------------------------------------------------------------------------
def _ref(val):
    m = re.match(r"(\d+) 0 R", val or "")
    return int(m.group(1)) if m else 0


class _Res:
    """Resource lookup for a page or a form XObject."""

    def __init__(self, doc, xref, page=None):
        self.doc, self.xref, self.page = doc, xref, page
        self.cache = {}

    def get(self, kind, name):
        key = (kind, name)
        if key in self.cache:
            return self.cache[key]
        x = 0
        try:
            t, v = self.doc.xref_get_key(self.xref, f"Resources/{kind}/{name}")
            x = _ref(v) if t == "xref" else 0
        except Exception:
            x = 0
        if not x and self.page is not None and kind == "XObject":   # inherited resources
            try:
                for it in self.page.get_images(full=True):
                    if it[7] == name:
                        x = it[0]
                for it in self.page.get_xobjects():
                    if it[1] == name:
                        x = it[0]
            except Exception:
                pass
        self.cache[key] = x
        return x


def layer_names(doc):
    """{ocg xref: name}"""
    try:
        return {x: v.get("name", f"Layer {x}") for x, v in doc.get_ocgs().items()}
    except Exception:
        return {}


class PageObjects:
    """All objects of one page. Coordinates: page space (unrotated, MuPDF orientation)."""

    def __init__(self, doc, page, max_items=400000):
        self.doc = doc
        self.paths, self.images, self.texts, self.forms, self.tables = [], [], [], [], []
        self.bts = []            # whole text objects (BT … ET) of the page itself: where each text line starts
        self.truncated = False
        self.layers = layer_names(doc)
        self.tm = page.transformation_matrix
        self.max_items = max_items
        self.pno = page.number
        self.contents = set(page.get_contents())
        self.remap = {}          # shared form xref -> this page's own copy (made on the first edit)
        res = _Res(doc, page.xref, page)
        state = {"ctm": pymupdf.Matrix(1, 0, 0, 1, 0, 0), "stack": [], "mc": [], "owner": []}
        for xref in page.get_contents():
            try:
                data = doc.xref_stream(xref) or b""
            except Exception:
                continue
            self._walk(xref, data, res, state, 0)

    # ---- helpers ----
    def _layer(self, mc):
        for x in reversed(mc):
            if x:
                return x
        return 0

    def _walk(self, sxref, data, res, st, depth):
        ops = []                 # operands since the last operator
        path_pts, segs = [], []
        cur = start = None
        arr_depth = 0
        for kind, val, a, b in tokenize(data):
            if kind != "op":
                if kind == "arr_open":
                    arr_depth += 1
                elif kind == "arr_close":
                    arr_depth -= 1
                ops.append((kind, val, a, b))
                continue
            op = val
            o0 = ops[0][2] if ops else a              # where the operands of this operator begin
            nums = [v for k, v, _, _ in ops if k == "num"]
            if op == b"q":
                st["stack"].append(st["ctm"])
                st.setdefault("gstack", []).append(st.get("gs"))
            elif op == b"Q":
                if st["stack"]:
                    st["ctm"] = st["stack"].pop()
                if st.get("gstack"):
                    st["gs"] = st["gstack"].pop()
            elif op == b"gs":
                names = [v for k, v, _, _ in ops if k == "name"]
                if names and names[-1].startswith(b"DAgs"):
                    st["gs"] = names[-1].decode("latin-1")
            elif op == b"cm" and len(nums) >= 6:
                st["ctm"] = pymupdf.Matrix(*nums[-6:]) * st["ctm"]
            elif op in PATH_OPS:
                M = st["ctm"] * self.tm
                if not path_pts and not segs:
                    start = o0
                if op == b"m" and len(nums) >= 2:
                    cur = pymupdf.Point(nums[-2], nums[-1]) * M
                    path_pts.append(cur)
                    sub_start = cur
                    st["sub"] = cur
                elif op == b"l" and len(nums) >= 2 and cur is not None:
                    p = pymupdf.Point(nums[-2], nums[-1]) * M
                    segs.append((cur, p))
                    path_pts.append(p)
                    cur = p
                elif op in (b"c", b"v", b"y") and len(nums) >= 4 and cur is not None:
                    pts = [pymupdf.Point(nums[k], nums[k + 1]) * M for k in range(0, len(nums) - 1, 2)][-3:]
                    prev = cur
                    for p in pts:                    # control polygon is close enough for picking
                        segs.append((prev, p))
                        prev = p
                    path_pts.extend(pts)
                    cur = pts[-1]
                elif op == b"h" and cur is not None and st.get("sub") is not None:
                    segs.append((cur, st["sub"]))
                    cur = st["sub"]
                elif op == b"re" and len(nums) >= 4:
                    x, y, w, h = nums[-4:]
                    c = [pymupdf.Point(x, y) * M, pymupdf.Point(x + w, y) * M,
                         pymupdf.Point(x + w, y + h) * M, pymupdf.Point(x, y + h) * M]
                    segs += [(c[0], c[1]), (c[1], c[2]), (c[2], c[3]), (c[3], c[0])]
                    path_pts += c
                    cur = st["sub"] = c[0]          # "re" starts its own closed subpath
            elif op in PAINT or op == b"n":
                if op != b"n" and path_pts and len(self.paths) < self.max_items:
                    r = pymupdf.Rect(path_pts[0], path_pts[0])
                    for p in path_pts[1:]:
                        r |= p
                    self.paths.append({"stream": sxref, "op": (a, b), "start": start, "rect": r,
                                       "segs": segs if len(segs) < 4000 else segs[:4000],
                                       "layer": self._layer(st["mc"]), "fill": op not in (b"S", b"s"),
                                       "owner": st["owner"][-1] if st["owner"] else None,
                                       "ctm": pymupdf.Matrix(st["ctm"])})
                elif len(self.paths) >= self.max_items:
                    self.truncated = True
                path_pts, segs, cur = [], [], None
            elif op == b"BDC":
                names = [v for k, v, _, _ in ops if k == "name"]
                lay = 0
                if len(names) >= 2 and names[0] == b"OC":
                    lay = res.get("Properties", names[1].decode("latin-1"))
                elif names and names[0] == b"OC":
                    dicts = [v for k, v, _, _ in ops if k == "dict"]
                    if dicts:
                        lay = _ref(re.search(rb"/OCGs?\s*(\d+ 0 R)", dicts[0]).group(1).decode()) \
                            if re.search(rb"/OCGs?\s*(\d+ 0 R)", dicts[0]) else 0
                st["mc"].append(lay)
            elif op == b"BMC":
                st["mc"].append(0)
            elif op == b"EMC":
                if st["mc"]:
                    st["mc"].pop()
            elif op == b"BT":
                st["bt"] = {"stream": sxref, "a": a, "ctm": pymupdf.Matrix(st["ctm"]), "starts": [],
                            "depth": depth, "layer": self._layer(st["mc"])}
                st["tlm"] = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
                st["tmx"] = pymupdf.Matrix(st["tlm"])
            elif op == b"ET":
                bt = st.pop("bt", None)
                if bt and bt["stream"] == sxref and bt["depth"] == 0 and bt["starts"]:
                    self.bts.append({"stream": sxref, "span": (bt["a"], b), "ctm": bt["ctm"],
                                     "starts": bt["starts"], "layer": bt["layer"]})
            elif op in (b"Td", b"TD") and len(nums) >= 2:
                if op == b"TD":
                    st["tl"] = -nums[-1]
                st["tlm"] = pymupdf.Matrix(1, 0, 0, 1, nums[-2], nums[-1]) * st.get("tlm", pymupdf.Matrix(1, 0, 0, 1, 0, 0))
                st["tmx"] = pymupdf.Matrix(st["tlm"])
            elif op == b"Tm" and len(nums) >= 6:
                st["tlm"] = pymupdf.Matrix(*nums[-6:])
                st["tmx"] = pymupdf.Matrix(st["tlm"])
            elif op == b"TL" and nums:
                st["tl"] = nums[-1]
            elif op == b"T*":
                st["tlm"] = pymupdf.Matrix(1, 0, 0, 1, 0, -st.get("tl", 0)) * st.get("tlm", pymupdf.Matrix(1, 0, 0, 1, 0, 0))
                st["tmx"] = pymupdf.Matrix(st["tlm"])
            elif op in TEXT_SHOW:
                if op in (b"'", b'"'):
                    st["tlm"] = pymupdf.Matrix(1, 0, 0, 1, 0, -st.get("tl", 0)) * st.get("tlm", pymupdf.Matrix(1, 0, 0, 1, 0, 0))
                    st["tmx"] = pymupdf.Matrix(st["tlm"])
                self.texts.append({"stream": sxref, "span": (o0, b), "layer": self._layer(st["mc"])})
                p0 = pymupdf.Point(0, 0) * (st.get("tmx", pymupdf.Matrix(1, 0, 0, 1, 0, 0)) * st["ctm"] * self.tm)
                if st.get("bt") is not None:
                    st["bt"]["starts"].append(p0)
                if st.get("form_starts") is not None:
                    st["form_starts"].append(p0)
            elif op == b"Do":
                names = [v for k, v, _, _ in ops if k == "name"]
                if names:
                    nm = names[-1].decode("latin-1")
                    x = res.get("XObject", nm)
                    sub = ""
                    try:
                        sub = self.doc.xref_get_key(x, "Subtype")[1] if x else ""
                    except Exception:
                        pass
                    if sub == "/Image":
                        r = pymupdf.Rect(0, 0, 1, 1) * (st["ctm"] * self.tm)
                        self.images.append({"stream": sxref, "span": (o0, b), "name": nm, "xref": x,
                                            "ctm": pymupdf.Matrix(st["ctm"]), "rect": r,
                                            "layer": self._layer(st["mc"]), "top": depth == 0, "gs": st.get("gs"),
                                            "owner": st["owner"][-1] if st["owner"] else None})
                    elif sub == "/Form" and x and depth < 12:
                        oc = 0
                        try:
                            t, v = self.doc.xref_get_key(x, "OC")
                            oc = _ref(v) if t == "xref" else 0
                        except Exception:
                            pass
                        try:
                            t, v = self.doc.xref_get_key(x, "Matrix")
                            fm = pymupdf.Matrix(*[float(s) for s in v.strip("[]").split()]) if t == "array" \
                                else pymupdf.Matrix(1, 0, 0, 1, 0, 0)
                        except Exception:
                            fm = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
                        try:
                            t, v = self.doc.xref_get_key(x, "BBox")
                            bb = pymupdf.Rect(*[float(s) for s in v.strip("[]").split()]) if t == "array" else None
                        except Exception:
                            bb = None
                        spec = None
                        try:
                            t, v = self.doc.xref_get_key(x, "DATable")
                            spec = v if t == "string" else None
                        except Exception:
                            pass
                        rect = (bb * (fm * st["ctm"] * self.tm)).normalize() if bb else None
                        rec = {"stream": sxref, "span": (o0, b), "xref": x, "layer": oc, "name": nm,
                               "ctm": pymupdf.Matrix(st["ctm"]), "rect": rect, "table": spec, "top": depth == 0,
                               "gs": st.get("gs")}
                        self.forms.append(rec)
                        if spec:
                            self.tables.append(rec)
                            st["owner"].append(("table", len(self.tables) - 1))
                        saved = st["ctm"]
                        st["stack"].append(saved)
                        st["ctm"] = fm * saved
                        st["mc"].append(oc)
                        top = depth == 0 and not spec
                        if top:            # a form drawn by the page (e.g. text written by this program)
                            st["form_starts"] = []
                            n_before = (len(self.paths), len(self.images))
                        try:
                            self._walk(x, self.doc.xref_stream(x) or b"", _Res(self.doc, x), st, depth + 1)
                        except Exception:
                            pass
                        if top:
                            fs = st.pop("form_starts", None)
                            if fs and (len(self.paths), len(self.images)) == n_before:   # nothing but text inside
                                self.bts.append({"stream": sxref, "span": (o0, b), "ctm": pymupdf.Matrix(saved),
                                                 "starts": fs, "layer": oc})
                        st["mc"].pop()
                        if spec:
                            st["owner"].pop()
                        st["ctm"] = st["stack"].pop() if st["stack"] else saved
            ops = []

    # ---- queries (page space) ----
    def layer_of(self, obj):
        x = obj.get("layer") or 0
        return self.layers.get(x, "") if x else ""


def seg_dist(p, a, b):
    vx, vy = b.x - a.x, b.y - a.y
    wx, wy = p.x - a.x, p.y - a.y
    L = vx * vx + vy * vy
    t = 0 if L == 0 else max(0.0, min(1.0, (wx * vx + wy * vy) / L))
    dx, dy = a.x + t * vx - p.x, a.y + t * vy - p.y
    return (dx * dx + dy * dy) ** 0.5


def _seg_hits_rect(a, b, r):
    if r.contains(a) or r.contains(b):
        return True
    edges = [(r.tl, r.tr), (r.tr, r.br), (r.br, r.bl), (r.bl, r.tl)]

    def ccw(p, q, s):
        return (s.y - p.y) * (q.x - p.x) > (q.y - p.y) * (s.x - p.x)
    for c, d in edges:
        if ccw(a, c, d) != ccw(b, c, d) and ccw(a, b, c) != ccw(a, b, d):
            return True
    return False


def pick(objs, p, tol):
    """Nearest object at point p (page space): ('image'|'path', index) or None. Lines win over big fills."""
    for i in range(len(objs.tables) - 1, -1, -1):      # a click inside a table selects the table
        r = objs.tables[i]["rect"]
        if r and r.contains(p):
            return ("table", i)
    best, bd = None, tol
    for i, ob in enumerate(objs.paths):
        if ob.get("owner"):
            continue
        r = ob["rect"]
        if not (r.x0 - tol <= p.x <= r.x1 + tol and r.y0 - tol <= p.y <= r.y1 + tol):
            continue
        for a, b in ob["segs"]:
            d = seg_dist(p, a, b)
            if d < bd:
                best, bd = ("path", i), d
    if best:
        return best
    for i in range(len(objs.images) - 1, -1, -1):        # top-most image first
        if objs.images[i]["rect"].contains(p):
            return ("image", i)
    return None


def select_box(objs, r, crossing):
    """Objects inside the box (window) or touching it (crossing), like AutoCAD."""
    out = []
    for i, ob in enumerate(objs.paths):
        if ob.get("owner"):
            continue
        pr = ob["rect"]
        if crossing:
            if not pr.intersects(r) and not r.contains(pr):
                continue
            if r.contains(pr) or any(_seg_hits_rect(a, b, r) for a, b in ob["segs"]):
                out.append(("path", i))
        elif r.contains(pr):
            out.append(("path", i))
    for i, im in enumerate(objs.images):
        if (crossing and im["rect"].intersects(r)) or r.contains(im["rect"]):
            out.append(("image", i))
    for i, tb in enumerate(objs.tables):
        if tb["rect"] and ((crossing and tb["rect"].intersects(r)) or r.contains(tb["rect"])):
            out.append(("table", i))
    return out


def _num(v):
    """A number as PDF wants it: never 1e-05 style (that breaks the page)."""
    t = f"{v:.6f}".rstrip("0").rstrip(".")
    return "0" if t in ("", "-0") else t


def record(objs, kind, i):
    return {"path": objs.paths, "image": objs.images, "table": objs.tables, "bt": objs.bts}[kind][i]


# --------------------------------------------------------------------------
# editing
# --------------------------------------------------------------------------
class SharedObject(Exception):
    """The object sits in a drawing part that other pages use too, and it can't be separated safely."""


def _uses(doc, x):
    n = 0
    for pg in doc:
        n += sum(1 for t in pg.get_xobjects() if t[0] == x)
    return n


def _point_to(doc, owner, name, old, new):
    """In owner's resources, make XObject `name` (now `old`) point to `new`. False if it can't be done safely."""
    t, v = doc.xref_get_key(owner, "Resources")
    if t == "xref":
        owner, path = _ref(v), "XObject"
    elif t == "dict":
        path = "Resources/XObject"
    else:
        return False                    # inherited resources: leave the file alone
    t, v = doc.xref_get_key(owner, path)
    if t == "xref":
        owner, path = _ref(v), ""
    elif t != "dict":
        return False
    key = f"{path}/{name}" if path else name
    if doc.xref_get_key(owner, key) != ("xref", f"{old} 0 R"):
        return False
    doc.xref_set_key(owner, key, f"{new} 0 R")
    return True


def _private(doc, objs, x):
    """The stream to edit for this page. A drawing part (form) that other places use too is copied first,
    and this page is pointed at the copy, so the change stays on this page."""
    if objs is None or x in objs.contents:
        return x
    if x in objs.remap:
        return objs.remap[x]
    if _uses(doc, x) <= 1:
        objs.remap[x] = x
        return x
    new = doc.get_new_xref()
    doc.update_object(new, "<<>>")
    doc.xref_copy(x, new)
    for xr, name, inv, _ in doc[objs.pno].get_xobjects():
        if xr != x:
            continue
        owner = doc[objs.pno].xref if inv == 0 else _private(doc, objs, inv)
        if not _point_to(doc, owner, name, x, new):
            raise SharedObject("This part of the drawing is shared with other pages and can't be changed "
                               "on this page alone.")
    objs.remap[x] = new
    return new


def _apply(doc, edits, objs=None):
    """edits: [(stream xref, start, end, replacement bytes)]"""
    by = {}
    for x, a, b, rep in edits:
        by.setdefault(_private(doc, objs, x), []).append((a, b, rep))
    for x, lst in by.items():
        data = bytearray(doc.xref_stream(x))
        done = None
        for a, b, rep in sorted(set(lst), key=lambda t: t[0], reverse=True):
            if done is not None and b > done:          # overlapping edit: skip
                continue
            data[a:b] = rep
            done = a
        doc.update_stream(x, bytes(data))


def delete_objects(doc, objs, items):
    edits = []
    for kind, i in items:
        if kind == "path":
            p = objs.paths[i]
            edits.append((p["stream"], p["op"][0], p["op"][1], b"n"))
        elif kind in ("image", "table", "bt"):
            im = record(objs, kind, i)
            edits.append((im["stream"], im["span"][0], im["span"][1], b""))
    _apply(doc, edits, objs)


def transform_object(doc, objs, kind, i, d_page, gs=None):
    """Apply a change given as a page-space matrix (move, scale, rotate) to an image or table.
    gs: optional name of an ExtGState (opacity) to use while drawing it."""
    im = record(objs, kind, i)
    tm = objs.tm
    D = tm * d_page * ~tm
    C = im["ctm"]
    M = C * D * ~C
    cm = " ".join(_num(v) for v in (M.a, M.b, M.c, M.d, M.e, M.f)).encode()
    g = (b"/" + gs.encode() + b" gs ") if gs else b""
    rep = b"q " + g + cm + b" cm /" + im["name"].encode("latin-1") + b" Do Q"
    _apply(doc, [(im["stream"], im["span"][0], im["span"][1], rep)], objs)


def _transform_edit(objs, kind, i, d_page):
    """The content-stream edit that applies a page-space change to one object."""
    rec = record(objs, kind, i)
    tm = objs.tm
    D = tm * d_page * ~tm
    C = rec["ctm"]
    M = C * D * ~C
    cm = " ".join(_num(v) for v in (M.a, M.b, M.c, M.d, M.e, M.f)).encode()
    if kind == "path":
        if rec.get("start") is None:
            return None
        return (rec["stream"], rec["start"], rec["op"][1], None, b"q " + cm + b" cm ", b" Q")
    if kind == "bt":           # a whole text object: wrapped, so the letters keep their own font exactly
        return (rec["stream"], rec["span"][0], rec["span"][1], None, b"q " + cm + b" cm ", b" Q")  # wrap the path
    rep = b"q " + cm + b" cm /" + rec["name"].encode("latin-1") + b" Do Q"
    return (rec["stream"], rec["span"][0], rec["span"][1], rep)


def transform_many(doc, objs, changes):
    """changes: [(kind, i, page-space matrix)] for lines, pictures and tables – applied in one go."""
    by = {}
    for kind, i, d in changes:
        e = _transform_edit(objs, kind, i, d)
        if e:
            by.setdefault(_private(doc, objs, e[0]), []).append(e)
    for x, lst in by.items():
        data = bytearray(doc.xref_stream(x))
        done = None
        for e in sorted(lst, key=lambda t: t[1], reverse=True):
            a, b = e[1], e[2]
            if done is not None and b > done:
                continue
            data[a:b] = (e[4] + bytes(data[a:b]) + e[5]) if e[3] is None else e[3]
            done = a
        doc.update_stream(x, bytes(data))


def rect_change(old, new):
    """Page-space matrix that maps rectangle old onto rectangle new."""
    sx = new.width / max(1e-6, old.width)
    sy = new.height / max(1e-6, old.height)
    return pymupdf.Matrix(1, 0, 0, 1, -old.x0, -old.y0) * pymupdf.Matrix(sx, 0, 0, sy, 0, 0) * \
        pymupdf.Matrix(1, 0, 0, 1, new.x0, new.y0)


def set_opacity(doc, page, objs, kind, i, alpha):
    """Draw an image / table half transparent etc. Only for objects drawn directly by the page."""
    im = record(objs, kind, i)
    name = f"DAgs{int(round(alpha * 100))}"
    owner = page.xref if im.get("top") else _private(doc, objs, im["stream"])
    gsdict = f"<</Type/ExtGState/ca {alpha:.2f}/CA {alpha:.2f}>>"
    try:
        target, key = owner, "Resources"
        t, v = doc.xref_get_key(target, key)
        if t == "xref":                         # resources kept in their own object
            target, key = _ref(v), ""
        path = (key + "/" if key else "") + "ExtGState"
        t, v = doc.xref_get_key(target, path)
        if t == "xref":
            doc.xref_set_key(_ref(v), name, gsdict)
        elif t == "null" or not t:
            doc.xref_set_key(target, path, f"<</{name} {gsdict}>>")
        else:
            doc.xref_set_key(target, f"{path}/{name}", gsdict)
    except Exception:
        return False
    transform_object(doc, objs, kind, i, pymupdf.Matrix(1, 0, 0, 1, 0, 0), gs=name)
    return True


def bring_to_front(doc, page, objs, kind, i):
    """Move an image / table to the top (drawn last)."""
    im = record(objs, kind, i)
    if not im.get("top"):
        return False
    C = im["ctm"]
    cm = " ".join(_num(v) for v in (C.a, C.b, C.c, C.d, C.e, C.f)).encode()
    g = (b"/" + im["gs"].encode() + b" gs ") if im.get("gs") else b""
    data = b"q " + g + cm + b" cm /" + im["name"].encode("latin-1") + b" Do Q"
    _apply(doc, [(im["stream"], im["span"][0], im["span"][1], b"")])
    page.wrap_contents()
    x = doc.get_new_xref()
    doc.update_object(x, "<<>>")
    doc.update_stream(x, data)
    t, v = doc.xref_get_key(page.xref, "Contents")
    refs = re.findall(r"\d+ 0 R", v) if t in ("array", "xref") else []
    doc.xref_set_key(page.xref, "Contents", "[" + " ".join(refs + [f"{x} 0 R"]) + "]")
    return True


def move_image(doc, objs, i, new_rect_page, kind="image"):
    """Place image (or table) i into a new rectangle (page space)."""
    transform_object(doc, objs, kind, i, rect_change(record(objs, kind, i)["rect"], new_rect_page))


def delete_layer(doc, page_objs_list, ocg):
    """Remove everything that belongs to layer `ocg` on the given pages, then remove the layer itself."""
    edits = []                  # all pages together: a form shared by several pages is cut once, not once per page
    for objs in page_objs_list:
        for p in objs.paths:
            if p["layer"] == ocg:
                edits.append((p["stream"], p["op"][0], p["op"][1], b"n"))
        for t in objs.texts:
            if t["layer"] == ocg:
                edits.append((t["stream"], t["span"][0], t["span"][1], b""))
        for im in objs.images:
            if im["layer"] == ocg:
                edits.append((im["stream"], im["span"][0], im["span"][1], b""))
        for f in objs.forms:
            if f["layer"] == ocg:
                edits.append((f["stream"], f["span"][0], f["span"][1], b""))
    _apply(doc, edits)
    # take the layer out of the layer list
    try:
        cat = doc.pdf_catalog()
        t, v = doc.xref_get_key(cat, "OCProperties")
        ref = f"{ocg} 0 R"
        if t == "xref":
            x = _ref(v)
            s = doc.xref_object(x, compressed=True)
            doc.update_object(x, re.sub(rf"\b{ocg} 0 R\b", "", s))
        elif t == "dict":
            doc.xref_set_key(cat, "OCProperties", re.sub(rf"\b{ocg} 0 R\b", "", v))
    except Exception:
        pass
