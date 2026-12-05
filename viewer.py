"""The document view: tiled rendering (fast for huge drawings), text selection, drawing tools,
measurements, markup/editing operations and the undo history."""
import html
import json
import math
import os
import random
import re
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path

import pymupdf
from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QImage, QKeySequence, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF, QTransform)
from PySide6.QtWidgets import (QApplication, QInputDialog, QLineEdit, QScrollArea, QWidget)

import engineering as eng
from fontfiles import find_font_file, guess_family
from inline import InlineEditor, NotePopup
import vectors
from brand import DARK, LIGHT
from util import APP_NAME, convert_digits, is_rtl

PAGE_GAP = 12
MIN_ZOOM, MAX_ZOOM = 0.05, 16.0
TILE = 512
MAX_UNDO = 40
MAX_UNDO_BYTES = 400 * 1024 * 1024
MEASURE_TAG = "DA-M"
LABEL_TAG = "DA-ML"

COUNT_SHAPES = ["circle", "square", "triangle", "diamond", "star", "hexagon", "cross", "check"]
SYMBOL_CHAR = {"circle": "●", "square": "■", "triangle": "▲", "diamond": "◆", "star": "★", "hexagon": "⬢",
               "cross": "✕", "check": "✓"}
_DEFAULT_COUNT = {"door": ("square", (0.10, 0.45, 0.85)), "window": ("diamond", (0.0, 0.6, 0.75)),
                  "column": ("hexagon", (0.35, 0.35, 0.35)), "light": ("star", (0.95, 0.65, 0.0)),
                  "socket": ("triangle", (0.85, 0.2, 0.2)), "sprinkler": ("circle", (0.1, 0.55, 0.95)),
                  "ac unit": ("cross", (0.0, 0.55, 0.3))}
_PALETTE = [(0.8, 0.07, 0.1), (0.1, 0.45, 0.85), (0.0, 0.6, 0.3), (0.95, 0.55, 0.0), (0.5, 0.25, 0.7), (0.0, 0.6, 0.65)]


def default_count_style(group):
    g = (group or "").strip().lower()
    if g in _DEFAULT_COUNT:
        shape, col = _DEFAULT_COUNT[g]
    else:
        h = sum(map(ord, g))
        shape, col = COUNT_SHAPES[h % 6], _PALETTE[h % len(_PALETTE)]
    return {"shape": shape, "color": col}


def symbol_points(shape, cx, cy, r):
    """Outline(s) of a count symbol around cx, cy (list of point lists)."""
    if shape == "triangle":
        return [[(cx, cy - r), (cx + r * 0.95, cy + r * 0.75), (cx - r * 0.95, cy + r * 0.75)]]
    if shape == "diamond":
        return [[(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]]
    if shape == "hexagon":
        return [[(cx + r * math.cos(math.radians(30 + 60 * k)), cy + r * math.sin(math.radians(30 + 60 * k)))
                 for k in range(6)]]
    if shape == "star":
        out = []
        for k in range(10):
            rr = r if k % 2 == 0 else r * 0.45
            a = math.radians(-90 + 36 * k)
            out.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
        return [out]
    if shape == "cross":
        return [[(cx - r, cy - r), (cx + r, cy + r)], [(cx - r, cy + r), (cx + r, cy - r)]]
    if shape == "check":
        return [[(cx - r, cy), (cx - r * 0.3, cy + r * 0.8), (cx + r, cy - r)]]
    return [[(cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r), (cx - r, cy + r)]]


LINE_TYPES = {"solid": None, "dashed": (4, 2), "dotted": (1, 1.5), "dashdot": (5, 2, 1, 2)}
CLOSED_ENDS = {pymupdf.PDF_ANNOT_LE_CLOSED_ARROW, pymupdf.PDF_ANNOT_LE_CIRCLE, pymupdf.PDF_ANNOT_LE_SQUARE,
               pymupdf.PDF_ANNOT_LE_DIAMOND}


def dash_array(kind, width):
    """Dash pattern for a line type, scaled to the line width (None = solid)."""
    pat = LINE_TYPES.get(kind or "solid")
    if not pat:
        return None
    k = max(1.0, float(width))
    return [max(1, int(round(v * k))) for v in pat]


DRAG_TOOLS = {"rect", "ellipse", "line", "arrow", "calib", "print_area", "table"}
POLY_TOOLS = {"len", "area"}
FREE_TOOLS = {"pen", "pen_hl"}
CLICK_TOOLS = {"note", "text"}
COUNT_TAG = "DA-C"


class PageWidget(QWidget):
    def __init__(self, viewer, index):
        super().__init__(viewer.container)
        self.viewer = viewer
        self.index = index
        self._press = None
        self._dragged = False
        self._pan = None
        self.setMouseTracking(True)
        self.setCursor(viewer.page_cursor())

    # ---- painting: only the visible tiles are rendered ----
    def paintEvent(self, e):
        v = self.viewer
        dpr = self.devicePixelRatioF()
        p = QPainter(self)
        W, H = int(round(self.width() * dpr)), int(round(self.height() * dpr))
        r = e.rect()
        x0, y0 = max(0, int(r.left() * dpr)), max(0, int(r.top() * dpr))
        x1, y1 = min(W, int(math.ceil((r.right() + 1) * dpr))), min(H, int(math.ceil((r.bottom() + 1) * dpr)))
        for ty in range(y0 // TILE, (y1 - 1) // TILE + 1):
            for tx in range(x0 // TILE, (x1 - 1) // TILE + 1):
                X0, Y0 = tx * TILE, ty * TILE
                TW, TH = min(TILE, W - X0), min(TILE, H - Y0)
                if TW <= 0 or TH <= 0:
                    continue
                pm = v.tile_pixmap(self.index, X0, Y0, TW, TH, dpr)
                p.drawPixmap(QRectF(X0 / dpr, Y0 / dpr, TW / dpr, TH / dpr), pm, QRectF(0, 0, TW, TH))
        if not getattr(v, "_grabbing", False):
            v.paint_overlays(self.index, p)

    def _pt(self, e):
        z = self.viewer.zoom
        return QPointF(e.position().x() / z, e.position().y() / z)

    # ---- mouse ----
    def mousePressEvent(self, e):
        v = self.viewer
        if e.button() == Qt.MiddleButton or (e.button() == Qt.LeftButton and v.tool == "hand"):
            self._pan = (e.globalPosition(), v.horizontalScrollBar().value(), v.verticalScrollBar().value())
            self.setCursor(Qt.ClosedHandCursor)
            return
        if e.button() == Qt.LeftButton:
            self._press = e.position()
            self._dragged = False
            v.tool_press(self.index, self._pt(e), e)

    def mouseMoveEvent(self, e):
        v = self.viewer
        if self._pan:
            g0, hx, vy = self._pan
            d = e.globalPosition() - g0
            v.horizontalScrollBar().setValue(int(hx - d.x()))
            v.verticalScrollBar().setValue(int(vy - d.y()))
            return
        if (e.buttons() & Qt.LeftButton) and self._press is not None:
            if not self._dragged and (e.position() - self._press).manhattanLength() > 4:
                self._dragged = True
        v.tool_move(self.index, self._pt(e), e, self._dragged and bool(e.buttons() & Qt.LeftButton))

    def mouseReleaseEvent(self, e):
        v = self.viewer
        if self._pan:
            self._pan = None
            self.setCursor(v.page_cursor())
            return
        if e.button() == Qt.LeftButton and self._press is not None:
            v.tool_release(self.index, self._pt(e), e, self._dragged)
        self._press = None
        self._dragged = False          # the selection must stop following the mouse once the button is up

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.viewer.tool_double(self.index, self._pt(e), e)

    def contextMenuEvent(self, e):
        z = self.viewer.zoom
        self.viewer.context_requested(self.index, QPointF(e.pos().x() / z, e.pos().y() / z), e.globalPos())


class Viewer(QScrollArea):
    pageChanged = Signal(int)
    stateChanged = Signal()           # content / history / modified changed
    selectionChanged = Signal()
    toolChanged = Signal(str)
    message = Signal(str)
    requestNote = Signal(int, QPointF)
    requestText = Signal(int, QPointF)
    requestAnnot = Signal(int, int)
    requestContext = Signal(int, QPointF, object)
    requestCalibrate = Signal(int, float)
    requestPrintArea = Signal(int, object)
    requestObjectMenu = Signal(int, QPointF, object)
    requestImageSize = Signal(int, int)
    requestTableEdit = Signal(int, int)
    layersChanged = Signal()
    stampChanged = Signal()

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.store = main.store
        self.doc = None
        self.path = None
        self.zoom = 1.0
        self.rot = 0
        self.night = False
        self.tool = None
        self.pending_image = None       # QImage for the 'image' tool (signature / stamp / picture)
        self.stamp_angle = 0.0
        self.pending_table = None
        self.objs_cache = {}
        self.osel = None          # selected objects: {'page': idx, 'items': [(kind, i)]}
        self.odrag = None
        self.place_repeat = None
        self.ghost = None
        self.inline = None
        self.draft = None
        self.hover = None
        self.snap_pt = None
        self.base_rot = []
        self.pages = []
        self.page_sizes = []
        self.cache = OrderedDict()
        self.dlists = OrderedDict()
        self.snaps = {}
        self.words_cache = {}
        self.hits = []
        self.hit_pos = -1
        self.sel = None
        self.sel_set = None
        self._sel_box = None
        self._anchor_word = None
        self.undo, self.redo = [], []
        self.undo_bytes = 0
        self.hist, self.pos, self.hist_off = [], 0, 0
        self.modified = False
        self.scales = {}
        self.scale_default = None
        self.unit = "m"
        self.container = QWidget()
        self.setWidget(self.container)
        self.setWidgetResizable(False)
        self.setAlignment(Qt.AlignHCenter)
        self.setLayoutDirection(Qt.LeftToRight)     # the page area is never mirrored, also in Arabic
        self.verticalScrollBar().valueChanged.connect(self._scrolled)
        self.setFocusPolicy(Qt.StrongFocus)
        self.set_night(False)

    # ------------------------------------------------------------------
    # document lifecycle
    # ------------------------------------------------------------------
    def load(self, path, password=None):
        data = Path(path).read_bytes()          # in memory: never locks the file on disk
        doc = pymupdf.open(stream=data, filetype="pdf")
        if doc.needs_pass:
            while not doc.authenticate(password or ""):
                pw, ok = QInputDialog.getText(self, APP_NAME, "This file is password protected.\nPassword:",
                                              QLineEdit.Password)
                if not ok:
                    doc.close()
                    return False
                password = pw
        self.close_doc()
        self.doc, self.path = doc, path
        self.undo, self.redo, self.undo_bytes = [], [], 0
        self.hist, self.pos, self.hist_off = [], 0, 0
        self.modified = False
        self.base_rot = [pg.rotation for pg in doc]
        st = self.store.file_state(path)
        self.rot = st.get("rot", 0)
        self.scales = {int(k): v for k, v in st.get("scales", {}).items()}
        self.scale_default = st.get("scale_default")
        self.unit = st.get("unit", self.store.get("unit", "m"))
        self._build_pages()
        self.apply_rotation(initial=True)
        if "zoom" in st:
            self.zoom = st["zoom"]
        else:
            self.fit_width(refresh=False)
        self.relayout()
        self.goto_page(st.get("page", 0))
        self.stateChanged.emit()
        return True

    def close_doc(self):
        self.close_inline(False)
        self.save_state()
        for w in self.pages:
            w.deleteLater()
        self.pages = []
        self.cache, self.dlists, self.snaps, self.words_cache = OrderedDict(), OrderedDict(), {}, {}
        self.hits, self.hit_pos, self.sel, self._anchor_word, self.draft = [], -1, None, None, None
        if self.doc:
            self.doc.close()
        self.doc = None

    def save_state(self):
        if self.doc and self.path:
            self.store.set_file_state(self.path, {
                "page": self.current_page(), "zoom": self.zoom, "rot": self.rot,
                "scales": {str(k): v for k, v in self.scales.items()},
                "scale_default": self.scale_default, "unit": self.unit})

    def _build_pages(self):
        self.inline = None
        for w in self.pages:
            w.deleteLater()
        self.pages = []
        for i in range(len(self.doc)):
            w = PageWidget(self, i)
            w.show()
            self.pages.append(w)

    @contextmanager
    def _base_rotation(self):
        """Show pages with their real (file) rotation, e.g. for saving or editing."""
        for i, pg in enumerate(self.doc):
            pg.set_rotation(self.base_rot[i])
        try:
            yield
        finally:
            self.base_rot = [pg.rotation for pg in self.doc]
            for i, pg in enumerate(self.doc):
                pg.set_rotation((self.base_rot[i] + self.rot) % 360)

    def snapshot_bytes(self):
        with self._base_rotation():
            return self.doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_NONE)

    def apply_rotation(self, initial=False):
        page = self.current_page() if not initial else 0
        for i, pg in enumerate(self.doc):
            pg.set_rotation((self.base_rot[i] + self.rot) % 360)
        self.page_sizes = [(pg.rect.width, pg.rect.height) for pg in self.doc]
        self.invalidate(words=True)
        self.snaps.clear()
        self.clear_selection()
        self.hits, self.hit_pos = [], -1
        if not initial:
            self.relayout()
            self.goto_page(page)

    def total_rotation(self, idx):
        return (self.base_rot[idx] + self.rot) % 360

    def invalidate(self, words=False):
        """Drop rendered tiles/display lists (after the page content changed)."""
        self.cache.clear()
        self.dlists.clear()
        if words:
            self.words_cache.clear()
            self.objs_cache.clear()
            self.osel = None
            self.odrag = None
        for w in self.pages:
            w.update()

    # ------------------------------------------------------------------
    # history: every change is a labelled step that can be undone / redone
    # ------------------------------------------------------------------
    def mutate(self, fn, label="Edit"):
        anchor = self._anchor()
        snap = self.snapshot_bytes()
        try:
            with self._base_rotation():
                fn(self.doc)
        except Exception:
            self._restore(snap, anchor)
            raise
        del self.hist[self.pos:]                       # a new change discards the 'redo' branch
        self.redo.clear()
        self.hist.append({"label": label, "time": time.time()})
        self.pos = len(self.hist)
        self.undo.append(snap)
        self.undo_bytes += len(snap)
        while self.undo and (len(self.undo) > MAX_UNDO or self.undo_bytes > MAX_UNDO_BYTES):
            self.undo_bytes -= len(self.undo.pop(0))
            self.hist_off += 1
        self.modified = True
        self._refresh(anchor)
        self.stateChanged.emit()

    def _restore(self, data, anchor):
        old = self.doc
        self.doc = pymupdf.open(stream=data, filetype="pdf")
        old.close()
        self.base_rot = [pg.rotation for pg in self.doc]
        for i, pg in enumerate(self.doc):
            pg.set_rotation((self.base_rot[i] + self.rot) % 360)
        self._refresh(anchor)

    def _refresh(self, anchor):
        n = len(self.doc)
        if n != len(self.pages):
            self._build_pages()
        self.page_sizes = [(pg.rect.width, pg.rect.height) for pg in self.doc]
        self.snaps.clear()
        self.hits, self.hit_pos = [], -1
        self.clear_selection()
        self.invalidate(words=True)
        self.relayout()
        if anchor:
            self._restore_anchor(min(anchor[0], n - 1), anchor[1])
        self._scrolled()

    def can_undo(self):
        return self.pos > self.hist_off and bool(self.undo)

    def can_redo(self):
        return bool(self.redo)

    def undo_step(self):
        if not self.can_undo():
            return
        anchor = self._anchor()
        cur = self.snapshot_bytes()
        self.redo.append(cur)
        prev = self.undo.pop()
        self.undo_bytes -= len(prev)
        self.pos -= 1
        self._restore(prev, anchor)
        self.modified = True
        self.stateChanged.emit()

    def redo_step(self):
        if not self.can_redo():
            return
        anchor = self._anchor()
        cur = self.snapshot_bytes()
        self.undo.append(cur)
        self.undo_bytes += len(cur)
        nxt = self.redo.pop()
        self.pos += 1
        self._restore(nxt, anchor)
        self.modified = True
        self.stateChanged.emit()

    def goto_history(self, target):
        """Jump to the document state after `target` changes (0 = before the first change)."""
        target = max(self.hist_off, min(len(self.hist), target))
        while self.pos > target and self.can_undo():
            self.undo_step()
        while self.pos < target and self.can_redo():
            self.redo_step()

    def save(self, path=None):
        path = path or self.path
        tmp = path + ".tmp"
        with self._base_rotation():
            self.doc.save(tmp, garbage=3, deflate=True)
        os.replace(tmp, path)
        self.path = path
        self.modified = False
        self.stateChanged.emit()

    # ------------------------------------------------------------------
    # layout, navigation, zoom
    # ------------------------------------------------------------------
    def relayout(self):
        if not self.doc or not self.pages:
            return
        vw = self.viewport().width()
        z = self.zoom
        maxw = max(w for w, _ in self.page_sizes) * z
        total_w = max(vw, int(maxw) + 2 * PAGE_GAP)
        y = PAGE_GAP
        for w, (pw, ph) in zip(self.pages, self.page_sizes):
            wi, hi = max(1, int(pw * z)), max(1, int(ph * z))
            w.setFixedSize(wi, hi)
            w.move((total_w - wi) // 2, y)
            y += hi + PAGE_GAP
        self.container.setFixedSize(total_w, y)
        self.container.update()
        if self.inline:
            self.inline.reposition()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.doc and self.pages:
            anchor = self._anchor()
            self.relayout()
            self._restore_anchor(*anchor)

    def _anchor(self):
        if not self.pages:
            return None
        i = self.current_page()
        w = self.pages[i]
        return i, (self.verticalScrollBar().value() - w.y()) / max(1, w.height())

    def _restore_anchor(self, i, frac):
        w = self.pages[i]
        self.verticalScrollBar().setValue(int(w.y() + frac * w.height()))

    def current_page(self):
        if not self.pages:
            return 0
        top = self.verticalScrollBar().value() + 40
        for i, w in enumerate(self.pages):
            if w.y() + w.height() > top:
                return i
        return len(self.pages) - 1

    def goto_page(self, i):
        if not self.pages:
            return
        i = max(0, min(len(self.pages) - 1, i))
        self.verticalScrollBar().setValue(self.pages[i].y() - PAGE_GAP)
        self._scrolled()

    def _scrolled(self, *_):
        if self.doc and self.pages:
            self.pageChanged.emit(self.current_page())

    def set_zoom(self, z, focus=None):
        """Zoom, keeping the point under `focus` (viewport coordinates) fixed."""
        if not self.doc or not self.pages:
            return
        z = max(MIN_ZOOM, min(MAX_ZOOM, z))
        if abs(z - self.zoom) < 1e-4:
            return
        if focus is None:
            focus = QPointF(self.viewport().width() / 2, self.viewport().height() / 2)
        cx = self.horizontalScrollBar().value() + focus.x()
        cy = self.verticalScrollBar().value() + focus.y()
        # which page is under the focus, and where inside it (as a fraction)?
        idx = min(range(len(self.pages)),
                  key=lambda i: 0 if self.pages[i].y() <= cy <= self.pages[i].y() + self.pages[i].height()
                  else min(abs(cy - self.pages[i].y()), abs(cy - self.pages[i].y() - self.pages[i].height())))
        w = self.pages[idx]
        fx = (cx - w.x()) / max(1, w.width())
        fy = (cy - w.y()) / max(1, w.height())
        self.zoom = z
        self.relayout()
        w = self.pages[idx]
        self.horizontalScrollBar().setValue(int(w.x() + fx * w.width() - focus.x()))
        self.verticalScrollBar().setValue(int(w.y() + fy * w.height() - focus.y()))
        self._scrolled()
        self.stateChanged.emit()

    def fit_width(self, refresh=True):
        if not self.doc or not self.page_sizes:
            return
        avail = self.viewport().width() - 2 * PAGE_GAP - 2
        z = avail / self.page_sizes[self.current_page()][0]
        if refresh:
            self.set_zoom(z)
        else:
            self.zoom = max(MIN_ZOOM, min(MAX_ZOOM, z))

    def fit_page(self):
        if not self.doc or not self.page_sizes:
            return
        w, h = self.page_sizes[self.current_page()]
        avail_w = self.viewport().width() - 2 * PAGE_GAP - 2
        avail_h = self.viewport().height() - 2 * PAGE_GAP
        self.set_zoom(min(avail_w / w, avail_h / h))
        self.goto_page(self.current_page())

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.set_zoom(self.zoom * (1.12 if e.angleDelta().y() > 0 else 1 / 1.12), e.position())
            e.accept()
        elif e.modifiers() & Qt.ShiftModifier:
            hb = self.horizontalScrollBar()
            hb.setValue(hb.value() - e.angleDelta().y())
            e.accept()
        else:
            super().wheelEvent(e)

    # ------------------------------------------------------------------
    # rendering (display list + tiles)
    # ------------------------------------------------------------------
    def _dlist(self, idx):
        dl = self.dlists.get(idx)
        if dl is None:
            dl = self.doc[idx].get_displaylist()
            self.dlists[idx] = dl
            while len(self.dlists) > 8:
                self.dlists.popitem(last=False)
        else:
            self.dlists.move_to_end(idx)
        return dl

    def tile_pixmap(self, idx, X0, Y0, TW, TH, dpr):
        key = (idx, X0, Y0, round(self.zoom * dpr, 4), self.rot, self.night)
        pm = self.cache.get(key)
        if pm is not None:
            self.cache.move_to_end(key)
            return pm
        s = self.zoom * dpr
        clip = pymupdf.Rect((X0 + 0.01) / s, (Y0 + 0.01) / s, (X0 + TW - 0.01) / s, (Y0 + TH - 0.01) / s)
        try:
            pix = self._dlist(idx).get_pixmap(matrix=pymupdf.Matrix(s, s), clip=clip, alpha=False)
        except Exception:
            pix = self.doc[idx].get_pixmap(matrix=pymupdf.Matrix(s, s), clip=clip, alpha=False)
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
        if (pix.width, pix.height) != (TW, TH):
            canvas = QImage(TW, TH, QImage.Format_RGB888)
            canvas.fill(Qt.white)
            qp = QPainter(canvas)
            qp.drawImage(0, 0, img)
            qp.end()
            img = canvas
        if self.night:
            img.invertPixels()
        pm = QPixmap.fromImage(img)
        self.cache[key] = pm
        while len(self.cache) > 150:
            self.cache.popitem(last=False)
        return pm

    def set_night(self, on):
        self.night = on
        self.cache.clear()
        bg = (DARK if on else LIGHT)["viewer"]
        self.setStyleSheet(f"QScrollArea {{ background: {bg}; border: none; }}")
        self.container.setStyleSheet(f"background: {bg};")
        self.container.update()
        for w in self.pages:
            w.update()

    # ------------------------------------------------------------------
    # tools
    # ------------------------------------------------------------------
    def page_cursor(self):
        if self.tool == "hand":
            return Qt.OpenHandCursor
        if self.tool == "objects":
            return Qt.ArrowCursor
        if self.tool == "textedit":
            return Qt.IBeamCursor
        if self.tool:
            return Qt.CrossCursor
        return Qt.IBeamCursor

    def set_tool(self, tool):
        if self.inline or getattr(self, "note_popup", None):
            self.close_inline(True)
        tool = tool or None
        if tool == "select":
            tool = None
        if tool != "objects":
            self.objbar_hide()
            self._hover = None
        self.tool = tool
        self.draft = None
        self.snap_pt = None
        for w in self.pages:
            w.setCursor(self.page_cursor())
            w.update()
        self.toolChanged.emit(tool or "select")

    def opts(self):
        return self.main.opts

    def _qcolor(self, alpha=255):
        r, g, b = self.opts()["color"]
        return QColor(int(r * 255), int(g * 255), int(b * 255), alpha)

    # -- snapping ------------------------------------------------------
    def _snap_index(self, idx):
        si = self.snaps.get(idx)
        if si is None:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                si = eng.SnapIndex(self.doc[idx])
            finally:
                QApplication.restoreOverrideCursor()
            self.snaps[idx] = si
        return si

    def _snapped(self, idx, pt, from_pt=None, shift=False):
        """pt is a QPointF in page view coordinates. Returns (x, y) and remembers the snap marker."""
        x, y = pt.x(), pt.y()
        self.snap_pt = None
        if shift and from_pt is not None:
            x, y = eng.ortho(from_pt, (x, y))
        if self.opts().get("snap", True) and self.tool in (POLY_TOOLS | {"calib", "line", "arrow"}):
            hit = self._snap_index(idx).nearest(x, y, 12.0 / self.zoom)
            if hit:
                x, y = hit
                self.snap_pt = (idx, hit)
        return (x, y)

    # -- mouse routing ---------------------------------------------------
    def tool_press(self, idx, pt, e):
        if self.inline or getattr(self, "note_popup", None):
            self.close_inline(True)
        t = self.tool
        if t is None:
            self.sel_begin(idx, pt, e)
            return
        if t == "objects":
            self.obj_press(idx, pt, e)
            return
        if t == "image" and getattr(self, "place_kind", "stamp") == "picture":
            self.draft = {"kind": "imgbox", "page": idx, "pts": [(pt.x(), pt.y()), (pt.x(), pt.y())]}
            return
        if t in DRAG_TOOLS:
            p = self._snapped(idx, pt, None, False)
            self.draft = {"kind": t, "page": idx, "pts": [p, p]}
        elif t in FREE_TOOLS:
            self.draft = {"kind": t, "page": idx, "pts": [(pt.x(), pt.y())]}
        elif t in POLY_TOOLS:
            if self.scale_for(idx) is None:
                self.message.emit("Set the drawing scale first: Measure → Calibrate (or choose a ratio).")
                return
            shift = bool(e.modifiers() & Qt.ShiftModifier)
            last = self.draft["pts"][-1] if self.draft and self.draft["page"] == idx else None
            p = self._snapped(idx, pt, last, shift)
            if not self.draft or self.draft["page"] != idx:
                self.draft = {"kind": t, "page": idx, "pts": [p]}
            else:
                self.draft["pts"].append(p)
            self.hover = p
        for w in self.pages:
            w.update()

    def tool_move(self, idx, pt, e, dragged):
        t = self.tool
        if t is None:
            if dragged:
                self.sel_extend(idx, pt)
            elif not (e.buttons() & Qt.LeftButton):
                on_text = self.on_text(idx, pt)
                self.pages[idx].setCursor(Qt.IBeamCursor if on_text else Qt.ArrowCursor)
            return
        if t == "objects":
            self.obj_move(idx, pt, e, dragged)
            return
        d = self.draft
        shift = bool(e.modifiers() & Qt.ShiftModifier)
        if t == "image":
            if self.draft and self.draft.get("kind") == "imgbox" and self.draft["page"] == idx:
                self.draft["pts"][1] = (pt.x(), pt.y())
                self.ghost = None
            else:
                self.ghost = (idx, pt.x(), pt.y())
            for w in self.pages:
                w.update()
            return
        if t in POLY_TOOLS:
            last = d["pts"][-1] if d and d["page"] == idx else None
            self.hover = self._snapped(idx, pt, last, shift)
            self.pages[idx].update()
            if d:
                for w in self.pages:
                    w.update()
        elif d and d["page"] == idx and t in DRAG_TOOLS:
            d["pts"][1] = self._snapped(idx, pt, d["pts"][0], shift)
            self.pages[idx].update()
        elif d and d["page"] == idx and t in FREE_TOOLS:
            x, y = pt.x(), pt.y()
            lx, ly = d["pts"][-1]
            if (x - lx) ** 2 + (y - ly) ** 2 > (1.5 / self.zoom) ** 2:
                d["pts"].append((x, y))
                self.pages[idx].update()
        elif t in DRAG_TOOLS:
            self._snapped(idx, pt, None, False)
            self.pages[idx].update()

    def tool_release(self, idx, pt, e, dragged):
        t = self.tool
        d = self.draft
        if t is None:
            self.sel_finish(idx)
            if not dragged and not getattr(self, "_no_drag", False) and not (e.modifiers() & Qt.ShiftModifier):
                self.page_clicked(idx, pt)
            return
        if t == "objects":
            self.obj_release(idx, pt, e, dragged)
            return
        if t == "textedit":
            if self.select_line_at(idx, pt):
                self.begin_inline_edit()
            else:
                self.message.emit("Click on the text you want to change.")
            return
        if t in CLICK_TOOLS:
            self.set_tool(None)
            if t == "note":
                self.open_note_new(idx, pt)
            else:
                self.begin_inline_add(idx, pt)
            return
        if t == "image":
            d = self.draft
            if d and d.get("kind") == "imgbox" and d["page"] == idx and eng.dist(d["pts"][0], d["pts"][1]) > 6 / self.zoom:
                self.draft = None
                (x0, y0), (x1, y1) = d["pts"]
                r = pymupdf.Rect(x0, y0, x1, y1).normalize()
                img = self.pending_image
                asp = img.width() / max(1, img.height())
                w = min(r.width, r.height * asp)                 # fit into the box, keep proportions
                self.commit_image(idx, ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2), None, width_pt=w)
                return
            self.draft = None
            self.commit_image(idx, (pt.x(), pt.y()), None)
            return
        if t == "count":
            self.commit_count(idx, pt)
            return
        if t in DRAG_TOOLS and d and d["page"] == idx:
            p0, p1 = d["pts"]
            self.draft = None
            self.snap_pt = None
            far = eng.dist(p0, p1) > 3 / self.zoom
            if far:
                if t == "calib":
                    self.requestCalibrate.emit(idx, eng.dist(p0, p1))
                    self._calib_page = idx
                elif t == "table":
                    self.commit_table(idx, pymupdf.Rect(p0, p1).normalize())
                elif t == "print_area":
                    self.set_tool(None)
                    r = pymupdf.Rect(p0, p1).normalize()
                    self.requestPrintArea.emit(idx, self.to_base_clip(idx, r))
                else:
                    self.commit_shape(t, idx, p0, p1)
            for w in self.pages:
                w.update()
        elif t in FREE_TOOLS and d and d["page"] == idx:
            self.draft = None
            if len(d["pts"]) >= 2:
                self.commit_pen(idx, d["pts"], t == "pen_hl")
            for w in self.pages:
                w.update()

    def tool_double(self, idx, pt, e):
        if self.tool in POLY_TOOLS and self.draft:
            self.finish_poly()
        elif self.tool is None:
            self.select_word_at(idx, pt)
            self._dbl_time, self._dbl_page, self._dbl_pt = time.time(), idx, QPointF(pt)
        elif self.tool == "objects":
            one = self._single(idx)
            if one and one[0] == "table":
                self.requestTableEdit.emit(idx, one[1])
            elif one and one[0] == "image":
                self.requestImageSize.emit(idx, one[1])
            elif one and one[0] == "text":
                self.edit_text_block(idx, one[1])
            elif one and one[0] == "annot":
                self.open_note(idx, one[1])

    def word_at(self, idx, pt, tol=2.0):
        for n, w in enumerate(self.words(idx)):
            if w[0] - tol <= pt.x() <= w[2] + tol and w[1] - tol <= pt.y() <= w[3] + tol:
                return n
        return None

    def select_word_at(self, idx, pt):
        """Double-click: the word under the mouse (letters between spaces)."""
        ch = self.chars(idx)
        i = self.char_at(idx, pt)
        if i is None:
            return False
        line = ch[i][5]
        a = b = i
        while a > 0 and ch[a - 1][5] == line and not ch[a - 1][4].isspace():
            a -= 1
        while b + 1 < len(ch) and ch[b + 1][5] == line and not ch[b + 1][4].isspace():
            b += 1
        self._set_sel(idx, a, b + 1)
        return True

    def select_all_page(self, idx):
        if self.chars(idx):
            self._set_sel(idx, 0, len(self.chars(idx)))

    def _set_sel(self, idx, a, b):
        """Select the letters a .. b-1 (reading order)."""
        self.sel = (idx, a, b)
        self.sel_set = None
        self._anchor_pos = (idx, a)
        self.pages[idx].update()
        self.selectionChanged.emit()

    def keyPressEvent(self, e):
        if self.tool == "objects" and self.pages:
            if e.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.osel:
                self.delete_selected_objects()
                return
            if e.matches(QKeySequence.SelectAll):
                self.select_all_objects()
                return
            if e.matches(QKeySequence.Copy) and self.copy_picture():
                return
            arrows = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
            if e.key() in arrows and self.osel:
                step = 10.0 if e.modifiers() & Qt.ShiftModifier else 1.0
                dx, dy = arrows[e.key()]
                self.nudge(dx * step, dy * step)
                return
            if e.key() == Qt.Key_Escape and self.osel:
                self.osel = None
                self.objbar_hide()
                self._obj_status()
                self.selectionChanged.emit()
                for w in self.pages:
                    w.update()
                return
            if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_F2) and self.osel:
                it = self._single(self.osel["page"], ("text",))
                if it:
                    self.edit_text_block(self.osel["page"], it[1])
                    return
        if e.key() == Qt.Key_Delete and self.tool is None and self.has_selection():
            self.delete_selected_text()             # Delete key removes the selected text
            return
        if e.matches(QKeySequence.SelectAll) and self.tool is None and self.pages:
            self.select_all_page(self.current_page())
            return
        if e.matches(QKeySequence.Copy):
            self.copy_selection()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.draft and self.tool in POLY_TOOLS:
            self.finish_poly()
        elif e.key() == Qt.Key_Backspace and self.draft and self.tool in POLY_TOOLS:
            self.draft["pts"].pop()
            if not self.draft["pts"]:
                self.draft = None
            for w in self.pages:
                w.update()
        elif self.tool == "image" and e.text() in ("+", "=", "-", "_", "[", "]"):
            o = self.opts()
            if e.text() in ("+", "="):
                o["stamp_w"] = min(400.0, o.get("stamp_w", 40.0) * 1.1)
            elif e.text() in ("-", "_"):
                o["stamp_w"] = max(5.0, o.get("stamp_w", 40.0) / 1.1)
            else:
                o["stamp_angle"] = ((o.get("stamp_angle", 0) + (5 if e.text() == "]" else -5) + 180) % 360) - 180
            self.new_angle()
            self.stampChanged.emit()
            for w in self.pages:
                w.update()
        elif e.key() == Qt.Key_Escape and (self.draft or self.tool):
            if self.draft:
                self.draft = None
                for w in self.pages:
                    w.update()
            else:
                self.set_tool(None)
        else:
            super().keyPressEvent(e)

    def context_requested(self, idx, pt, gpos):
        if self.tool in POLY_TOOLS and self.draft:
            self.finish_poly()
            return
        if self.tool == "objects":
            if not (self.osel and self.osel["page"] == idx):
                self.obj_press(idx, pt, None)
                self.odrag = None
            self.requestObjectMenu.emit(idx, pt, gpos)
            return
        if self.tool:
            self.set_tool(None)
            return
        if self.inline:
            self.close_inline(True)
        if not self.has_selection():
            self.select_word_at(idx, pt)
        self.requestContext.emit(idx, pt, gpos)

    def page_clicked(self, idx, pt):
        self.clear_selection()
        xref = self.annot_at(idx, pt)
        if xref:
            self.open_note(idx, xref)

    # ------------------------------------------------------------------
    # overlay painting (selection, search hits, drafts, snap marker)
    # ------------------------------------------------------------------
    def paint_overlays(self, idx, p):
        z = self.zoom
        theme = DARK if self.night else LIGHT
        for rect, current in self.hits_on(idx):
            col = QColor(255, 140, 0, 130) if current else QColor(255, 230, 0, 110)
            p.fillRect(QRectF(rect.x0 * z, rect.y0 * z, rect.width * z, rect.height * z), col)
        if getattr(self, "_sel_box", None) and self._sel_box[0] == idx:
            _, x0, y0, x1, y1 = self._sel_box
            p.setPen(QPen(QColor(51, 144, 255), 1, Qt.DashLine))
            p.setBrush(QColor(51, 144, 255, 25))
            p.drawRect(QRectF(QPointF(x0 * z, y0 * z), QPointF(x1 * z, y1 * z)).normalized())
            p.setBrush(Qt.NoBrush)
        if self.sel and self.sel[0] == idx:
            col = QColor(*theme["select"])
            for r in self.selection_rects(view=True)[1]:
                p.fillRect(QRectF(r.x0 * z, r.y0 * z, r.width * z, r.height * z), col)
        p.setRenderHint(QPainter.Antialiasing)
        d = self.draft
        if d and d["page"] == idx:
            self._paint_draft(p, d, z)
        if self.tool == "image" and self.pending_image is not None and self.ghost and self.ghost[0] == idx:
            rot, rect = self._stamp_geometry(self.ghost[1], self.ghost[2])
            p.setOpacity(0.65)
            p.drawImage(QRectF(rect.x0 * z, rect.y0 * z, rect.width * z, rect.height * z), rot)
            p.setOpacity(1.0)
            p.setPen(QPen(QColor("#00A86B"), 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(rect.x0 * z, rect.y0 * z, rect.width * z, rect.height * z))
        if self.tool == "objects":
            self.paint_objects(idx, p)
        if self.snap_pt and self.snap_pt[0] == idx:
            x, y = self.snap_pt[1]
            p.setPen(QPen(QColor("#00A86B"), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(x * z - 5, y * z - 5, 10, 10))

    def _paint_draft(self, p, d, z):
        kind, pts = d["kind"], d["pts"]
        col = self._qcolor()
        w = max(1.0, self.opts()["width"] * z)
        pen = QPen(col, w)
        pen.setStyle({"dashed": Qt.DashLine, "dotted": Qt.DotLine, "dashdot": Qt.DashDotLine}.get(
            self.opts().get("dash", "solid"), Qt.SolidLine))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setBrush(Qt.NoBrush)
        S = lambda q: QPointF(q[0] * z, q[1] * z)
        if kind == "imgbox":
            p.setPen(QPen(QColor("#00A86B"), 1.5, Qt.DashLine))
            p.setBrush(QColor(0, 168, 107, 30))
            p.drawRect(QRectF(S(pts[0]), S(pts[1])).normalized())
            return
        if kind == "table" and self.pending_table:
            r = QRectF(S(pts[0]), S(pts[1])).normalized()
            rows, cols = len(self.pending_table["cells"]), len(self.pending_table["cells"][0])
            p.setPen(QPen(QColor("#1A73E8"), 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r)
            for i in range(1, rows):
                y = r.top() + r.height() * i / rows
                p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            for j in range(1, cols):
                x = r.left() + r.width() * j / cols
                p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            return
        if kind == "print_area":
            p.setPen(QPen(QColor("#1A73E8"), 2, Qt.DashLine))
            p.setBrush(QColor(26, 115, 232, 30))
            p.drawRect(QRectF(S(pts[0]), S(pts[1])).normalized())
            return
        if kind in ("rect", "ellipse", "image"):
            r = QRectF(S(pts[0]), S(pts[1])).normalized()
            if kind == "image":
                pen = QPen(QColor("#00A86B"), 1.5, Qt.DashLine)
            p.setPen(pen)
            p.drawEllipse(r) if kind == "ellipse" else p.drawRect(r)
        elif kind in ("line", "arrow", "calib"):
            if kind == "calib":
                pen = QPen(QColor("#E6A100"), 2, Qt.DashLine)
            p.setPen(pen)
            a, b = S(pts[0]), S(pts[1])
            p.drawLine(a, b)
            if kind == "arrow":
                self._arrow_head(p, a, b, max(8, w * 4))
            if kind == "calib":
                p.setPen(QColor("#E6A100"))
                p.drawText(b + QPointF(8, -8), f"{eng.dist(pts[0], pts[1]):.1f} pt")
        elif kind in ("pen", "pen_hl"):
            if kind == "pen_hl":
                c = QColor(col)
                c.setAlpha(90)
                pen = QPen(c, max(1.0, 12 * z))
                pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            path = QPainterPath(S(pts[0]))
            for q in pts[1:]:
                path.lineTo(S(q))
            p.drawPath(path)
        elif kind in ("len", "area"):
            allp = list(pts) + ([self.hover] if self.hover else [])
            pen = QPen(QColor("#E6A100") if False else col, max(2.0, w))
            p.setPen(pen)
            poly = QPolygonF([S(q) for q in allp])
            if kind == "area" and len(allp) >= 3:
                c = QColor(col)
                c.setAlpha(50)
                p.setBrush(c)
                p.drawPolygon(poly)
                p.setBrush(Qt.NoBrush)
            else:
                p.drawPolyline(poly)
            for q in pts:
                p.setBrush(col)
                p.drawEllipse(S(q), 3, 3)
            sc = self.scale_for(d["page"])
            if sc and len(allp) >= 2:
                if kind == "len":
                    txt = eng.fmt_len(eng.path_length(allp) * sc, self.unit)
                else:
                    txt = eng.fmt_area(eng.polygon_area(allp) * sc * sc, self.unit) if len(allp) >= 3 else ""
                if txt:
                    p.setPen(col)
                    f = p.font()
                    f.setBold(True)
                    f.setPixelSize(13)
                    p.setFont(f)
                    p.drawText(S(allp[-1]) + QPointF(10, -10), txt)

    @staticmethod
    def _arrow_head(p, a, b, size):
        ang = math.atan2(b.y() - a.y(), b.x() - a.x())
        for da in (math.radians(155), -math.radians(155)):
            p.drawLine(b, QPointF(b.x() + size * math.cos(ang + da), b.y() + size * math.sin(ang + da)))

    # ------------------------------------------------------------------
    # text selection
    # ------------------------------------------------------------------
    def words(self, idx):
        key = (idx, self.rot)
        if key not in self.words_cache:
            pg = self.doc[idx]
            out = []
            for w in pg.get_text("words", sort=True):
                r = pymupdf.Rect(w[:4]) * pg.rotation_matrix  # text coords are unrotated
                out.append((r.x0, r.y0, r.x1, r.y1) + tuple(w[4:]))
            self.words_cache[key] = out
        return self.words_cache[key]

    # -- letters in reading order (what text selection works on) --
    def chars(self, idx):
        """[(x0, y0, x1, y1, letter, line number)] in reading order, screen orientation."""
        key = ("c", idx, self.rot)
        if key not in self.words_cache:
            pg = self.doc[idx]
            rm = pg.rotation_matrix
            out, lines = [], []
            try:
                d = pg.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES)
            except Exception:
                d = {"blocks": []}
            for b in d.get("blocks", []):
                if b.get("type", 0) != 0:
                    continue
                for ln in b.get("lines", []):
                    start = len(out)
                    for sp in ln.get("spans", []):
                        for c in sp.get("chars", []):
                            r = (pymupdf.Rect(c["bbox"]) * rm).normalize()
                            if r.is_empty and not c["c"].isspace():
                                r = pymupdf.Rect(r.x0, r.y0, r.x0 + 0.5, r.y1)
                            out.append((r.x0, r.y0, r.x1, r.y1, c["c"], len(lines)))
                    if len(out) > start:
                        lr = pymupdf.Rect(out[start][:4])
                        for c in out[start + 1:]:
                            lr |= pymupdf.Rect(c[:4])
                        ltr = out[-1][0] >= out[start][0]       # letters run left→right?
                        lines.append((lr, start, len(out) - 1, ltr))
            self.words_cache[key] = out
            self.words_cache[("l", idx, self.rot)] = lines
        return self.words_cache[key]

    def text_lines(self, idx):
        self.chars(idx)
        return self.words_cache[("l", idx, self.rot)]

    def _line_at(self, idx, x, y, strict=False, prefer=None):
        """The text line under / nearest to the point (None when strict and not on text)."""
        best, bd = None, 1e18
        for n, (r, a, b, ltr) in enumerate(self.text_lines(idx)):
            pad = max(2.0, r.height * 0.25)
            dy = 0 if r.y0 - pad <= y <= r.y1 + pad else min(abs(y - r.y0), abs(y - r.y1))
            dx = 0 if r.x0 <= x <= r.x1 else min(abs(x - r.x0), abs(x - r.x1))
            if strict and (dy > 0 or dx > 12):
                continue
            if prefer is not None and r.x0 < prefer.x1 and r.x1 > prefer.x0:
                dx *= 0.3                     # while dragging, stay in the column where the selection started
            # the line the mouse is vertically in wins; between two lines, the nearer centre wins
            d = dy * 1000 + dx + 4 * abs(y - (r.y0 + r.y1) / 2)
            if d < bd:
                best, bd = n, d
        return best

    def pos_at(self, idx, pt, strict=False, prefer=None):
        """Position between letters (0 .. number of letters) for a mouse point."""
        n = self._line_at(idx, pt.x(), pt.y(), strict, prefer)
        if n is None:
            return None
        r, a, b, ltr = self.text_lines(idx)[n]
        ch = self.chars(idx)
        x = pt.x()
        for i in range(a, b + 1):
            cx = (ch[i][0] + ch[i][2]) / 2
            if (ltr and x < cx) or (not ltr and x > cx):
                return i
        return b + 1

    def char_at(self, idx, pt):
        p = self.pos_at(idx, pt, strict=True)
        if p is None:
            return None
        ch = self.chars(idx)
        n = self._line_at(idx, pt.x(), pt.y(), True)
        r, a, b, ltr = self.text_lines(idx)[n]
        return max(a, min(b, p if p <= b else b))

    def on_text(self, idx, pt):
        return self._line_at(idx, pt.x(), pt.y(), strict=True) is not None

    def _sel_indices(self, idx):
        if not self.sel or self.sel[0] != idx or idx >= len(self.pages):
            return []
        if getattr(self, "sel_set", None):
            return sorted(self.sel_set)
        a, b = sorted(self.sel[1:3])
        return list(range(a, min(b, len(self.chars(idx)))))

    def clear_selection(self):
        old = self.sel
        self.sel = None
        self.sel_set = None
        self._sel_box = None
        self._anchor_pos = None
        if old and old[0] < len(self.pages):
            self.pages[old[0]].update()
        self.selectionChanged.emit()

    def sel_begin(self, idx, pt, e=None):
        """Press with the Select tool. On text: select letters from here to where the mouse goes (like a
        word processor). Shift+click: extend. Away from text: drag a box. Double-click = word, triple = line."""
        self.setFocus()
        now = time.time()
        anc = getattr(self, "_anchor_pos", None)
        if e is not None and (e.modifiers() & Qt.ShiftModifier) and anc and anc[0] == idx:
            p = self.pos_at(idx, pt)
            if p is not None:
                self.sel = (idx, anc[1], p)
                self.sel_set = None
                self.pages[idx].update()
                self.selectionChanged.emit()
            self._no_drag = False
            return
        dp = getattr(self, "_dbl_pt", None)
        if now - getattr(self, "_dbl_time", 0) < 0.45 and getattr(self, "_dbl_page", -1) == idx and dp is not None \
                and abs(dp.x() - pt.x()) + abs(dp.y() - pt.y()) < 8 / self.zoom:
            self.select_line_at(idx, pt)
            self._dbl_time = 0
            self._no_drag = True
            return
        self._no_drag = False
        self.clear_selection()
        if self.on_text(idx, pt):
            self._anchor_pos = (idx, self.pos_at(idx, pt))
            n = self._line_at(idx, pt.x(), pt.y(), True)
            self._anchor_line = self.text_lines(idx)[n][0] if n is not None else None
        else:
            self._sel_box = (idx, pt.x(), pt.y(), pt.x(), pt.y())

    def sel_extend(self, idx, pt):
        if getattr(self, "_no_drag", False):
            return
        if self._sel_box and self._sel_box[0] == idx:
            _, x0, y0, _, _ = self._sel_box
            self._sel_box = (idx, x0, y0, pt.x(), pt.y())
            r = pymupdf.Rect(x0, y0, pt.x(), pt.y()).normalize()
            hits = {n for n, c in enumerate(self.chars(idx)) if pymupdf.Rect(c[:4]).intersects(r)}
            if hits:
                self.sel = (idx, min(hits), max(hits) + 1)
                self.sel_set = hits
            else:
                self.sel, self.sel_set = None, None
            self.pages[idx].update()
            self.selectionChanged.emit()
            return
        anc = getattr(self, "_anchor_pos", None)
        if anc and anc[0] == idx:
            p = self.pos_at(idx, pt, prefer=getattr(self, "_anchor_line", None))
            if p is not None and (not self.sel or self.sel[2] != p):
                self.sel = (idx, anc[1], p)
                self.sel_set = None
                self.pages[idx].update()
                self.selectionChanged.emit()

    def sel_finish(self, idx):
        if self._sel_box:
            self._sel_box = None
            self.pages[idx].update()

    def select_line_at(self, idx, pt):
        n = self._line_at(idx, pt.x(), pt.y(), strict=True)
        if n is None:
            return False
        r, a, b, ltr = self.text_lines(idx)[n]
        self._set_sel(idx, a, b + 1)
        return True

    def has_selection(self):
        if not self.sel:
            return False
        ch = self.chars(self.sel[0])
        return any(not ch[i][4].isspace() for i in self._sel_indices(self.sel[0]))

    def selected_words(self, idx):
        """Words touched by the selection (used to find neighbours when editing)."""
        rects = self.selection_rects(view=True)[1] if self.sel and self.sel[0] == idx else []
        return [w for w in self.words(idx) if any(pymupdf.Rect(w[:4]).intersects(r) for r in rects)]

    def selected_text(self):
        if not self.sel:
            return ""
        idx = self.sel[0]
        ch = self.chars(idx)
        out, last = [], None
        for i in self._sel_indices(idx):
            c = ch[i]
            if last is not None and c[5] != last:
                out.append("\n")
            out.append(c[4])
            last = c[5]
        return "\n".join(l.strip() for l in "".join(out).split("\n")).strip()

    def copy_selection(self):
        t = self.selected_text()
        if t:
            QApplication.clipboard().setText(t)
        return bool(t)

    def selection_rects(self, view=False):
        """Selected letters merged per text line. `view` gives screen orientation, otherwise
        the page's real (unrotated) coordinates that annotations need."""
        idx = self.sel[0]
        dm = self.doc[idx].derotation_matrix
        ch = self.chars(idx)
        lines = {}
        for i in self._sel_indices(idx):
            c = ch[i]
            if c[4].isspace() and c[5] not in lines:
                continue                      # no leading spaces
            r = pymupdf.Rect(c[:4])
            lines[c[5]] = (lines[c[5]] | r) if c[5] in lines else r
        out = []
        for r in lines.values():
            out.append((r * dm).normalize() if not view else r)
        return idx, out

    # ------------------------------------------------------------------
    # scale and measurements
    # ------------------------------------------------------------------
    def scale_for(self, idx):
        return self.scales.get(idx, self.scale_default)

    def set_scale(self, idx, mm_per_pt, all_pages=False):
        if all_pages:
            self.scales = {i: mm_per_pt for i in range(len(self.pages))}
        else:
            self.scales[idx] = mm_per_pt
        self.scale_default = mm_per_pt
        self.stateChanged.emit()

    def set_unit(self, unit):
        self.unit = unit
        self.store.set("unit", unit)
        self.stateChanged.emit()

    def scale_text(self, idx):
        sc = self.scales.get(idx)
        if sc is None:
            return "Scale: not set" if self.scale_default is None else f"Scale: 1:{self.scale_default / eng.PT_MM:.0f} (default)"
        return f"Scale: 1:{sc / eng.PT_MM:.4g}"

    def _unrot(self, idx, pts):
        dm = self.doc[idx].derotation_matrix
        return [pymupdf.Point(x, y) * dm for x, y in pts]

    def finish_poly(self):
        d = self.draft
        self.draft = None
        self.snap_pt = None
        self.hover = None
        if not d:
            return
        pts = d["pts"]
        # a double-click adds the same point twice
        while len(pts) >= 2 and eng.dist(pts[-1], pts[-2]) < 1e-6:
            pts.pop()
        need = 3 if d["kind"] == "area" else 2
        if len(pts) >= need:
            self.commit_measure(d["kind"], d["page"], pts)
        for w in self.pages:
            w.update()

    def commit_measure(self, kind, idx, pts):
        sc = self.scale_for(idx)
        if sc is None:
            return
        unit = self.unit
        mid = uuid.uuid4().hex[:8]
        col = tuple(self.opts()["color"])
        if kind == "len":
            mm = eng.path_length(pts) * sc
            text = eng.fmt_len(mm, unit)
            subject = f"{MEASURE_TAG}|len|{mm:.4f}|{unit}|{mid}"
            content = f"Length: {text}"
            anchor = max(range(len(pts) - 1), key=lambda i: eng.dist(pts[i], pts[i + 1]))
            at = ((pts[anchor][0] + pts[anchor + 1][0]) / 2, (pts[anchor][1] + pts[anchor + 1][1]) / 2)
            label = text
        else:
            mm2 = eng.polygon_area(pts) * sc * sc
            per = eng.path_length(pts, closed=True) * sc
            text = eng.fmt_area(mm2, unit)
            subject = f"{MEASURE_TAG}|area|{mm2:.4f}|{unit}|{mid}"
            content = f"Area: {text}   Perimeter: {eng.fmt_len(per, unit)}"
            at = eng.centroid(pts)
            label = text
        up = self._unrot(idx, pts)
        R = self.total_rotation(idx)
        view_label = pymupdf.Rect(at[0] - (len(label) * 2.9 + 5), at[1] - 7, at[0] + (len(label) * 2.9 + 5), at[1] + 7)
        label_un = view_label * self.doc[idx].derotation_matrix
        width = float(self.opts()["width"])

        def fn(doc):
            pg = doc[idx]
            if kind == "len":
                a = pg.add_polyline_annot([(q.x, q.y) for q in up])
                a.set_colors(stroke=col)
            else:
                a = pg.add_polygon_annot([(q.x, q.y) for q in up])
                a.set_colors(stroke=col, fill=col)
                a.set_opacity(0.35)
            a.set_border(width=width)
            a.set_info(content=content, subject=subject, title=APP_NAME)
            a.update()
            lab = pg.add_freetext_annot(label_un, label, fontsize=9, fontname="helv", text_color=col,
                                        fill_color=(1, 1, 1), align=1, rotate=(360 - R) % 360)
            lab.set_info(subject=f"{LABEL_TAG}|{mid}", title=APP_NAME)
            lab.update()
        self.mutate(fn, f"{'Length' if kind == 'len' else 'Area'} {text} (p.{idx + 1})")
        self.message.emit(content)

    # ------------------------------------------------------------------
    # annotations: text marks, shapes, notes, pen, images
    # ------------------------------------------------------------------
    def annot_at(self, idx, pt):
        p = pymupdf.Point(pt.x(), pt.y()) * self.doc[idx].derotation_matrix
        found = None
        pg = self.doc[idx]  # keep a reference: annots die with their page object
        for a in pg.annots():
            if a.type[0] == pymupdf.PDF_ANNOT_POPUP:
                continue
            r = a.rect
            if r.x0 - 2 <= p.x <= r.x1 + 2 and r.y0 - 2 <= p.y <= r.y1 + 2:
                found = a.xref
        return found

    def annot_content(self, idx, xref):
        pg = self.doc[idx]
        for a in pg.annots():
            if a.xref == xref:
                return a.info.get("content", "")
        return ""

    @staticmethod
    def _find_annot(pg, xref):
        for a in pg.annots():
            if a.xref == xref:
                return a
        return None

    def set_annot_content(self, idx, xref, text):
        def fn(doc):
            pg = doc[idx]
            a = self._find_annot(pg, xref)
            if a:
                a.set_info(content=text)
                a.update()
        self.mutate(fn, f"Edit note (p.{idx + 1})")

    def delete_annot(self, idx, xref):
        def fn(doc):
            pg = doc[idx]
            a = self._find_annot(pg, xref)
            if not a:
                return
            subject = a.info.get("subject", "")
            mid = subject.split("|")[-1] if subject.startswith((MEASURE_TAG + "|", LABEL_TAG + "|", COUNT_TAG + "|")) else None
            pg.delete_annot(a)
            if mid:   # a measurement and its label go together
                for b in list(pg.annots()):
                    s = b.info.get("subject", "")
                    if s.startswith((MEASURE_TAG + "|", LABEL_TAG + "|", COUNT_TAG + "|")) and s.split("|")[-1] == mid:
                        pg.delete_annot(b)
        self.mutate(fn, f"Delete annotation (p.{idx + 1})")

    def annotate_selection(self, kind, note=None):
        if not self.has_selection():
            return
        idx, rects = self.selection_rects()
        col = tuple(self.opts()["color"])
        label = {"highlight": "Highlight", "underline": "Underline", "strikeout": "Strike-through"}[kind]

        def fn(doc):
            pg = doc[idx]
            quads = [r.quad for r in rects]
            if kind == "highlight":
                a = pg.add_highlight_annot(quads=quads)
                a.set_colors(stroke=self.opts().get("hl_color", (1, 0.92, 0.2)))
            elif kind == "underline":
                a = pg.add_underline_annot(quads=quads)
                a.set_colors(stroke=col)
            else:
                a = pg.add_strikeout_annot(quads=quads)
                a.set_colors(stroke=col)
            a.set_info(title=APP_NAME)
            if note:
                a.set_info(content=note)
            a.update()
        self.mutate(fn, f"{label} (p.{idx + 1})")

    def add_note(self, idx, pt, text):
        p = pymupdf.Point(pt.x(), pt.y()) * self.doc[idx].derotation_matrix

        def fn(doc):
            a = doc[idx].add_text_annot(p, text, icon="Note")
            a.set_info(title=APP_NAME)
            a.update()
        self.mutate(fn, f"Note (p.{idx + 1})")

    def commit_shape(self, kind, idx, p0, p1):
        o = self.opts()
        col, width = tuple(o["color"]), float(o["width"])
        up = self._unrot(idx, [p0, p1])
        names = {"rect": "Rectangle", "ellipse": "Ellipse", "line": "Line", "arrow": "Arrow"}

        dash = dash_array(o.get("dash", "solid"), width)
        fill = tuple(o["fill"]) if o.get("fill_on") and o.get("fill") else None
        opacity = float(o.get("opacity", 1.0))
        start, end = int(o.get("start", 0)), int(o.get("end", 0))
        if kind == "arrow" and not end and not start:
            end = pymupdf.PDF_ANNOT_LE_OPEN_ARROW

        def fn(doc):
            pg = doc[idx]
            if kind in ("rect", "ellipse"):
                r = pymupdf.Rect(up[0], up[1]).normalize()
                a = pg.add_rect_annot(r) if kind == "rect" else pg.add_circle_annot(r)
                a.set_colors(stroke=col, fill=fill)
            else:
                a = pg.add_line_annot(up[0], up[1])
                a.set_colors(stroke=col, fill=col if end in CLOSED_ENDS or start in CLOSED_ENDS else None)
                if start or end:
                    a.set_line_ends(start, end)
            a.set_border(width=width, dashes=dash)
            if opacity < 1:
                a.set_opacity(opacity)
            a.set_info(title=APP_NAME)
            a.update()
        self.mutate(fn, f"{names[kind]} (p.{idx + 1})")

    def commit_pen(self, idx, pts, highlighter):
        o = self.opts()
        col = tuple(o["color"])
        up = [(q.x, q.y) for q in self._unrot(idx, pts)]

        def fn(doc):
            a = doc[idx].add_ink_annot([up])
            a.set_colors(stroke=col)
            w = 12 if highlighter else float(o["width"])
            a.set_border(width=w, dashes=None if highlighter else dash_array(o.get("dash", "solid"), w))
            if highlighter:
                a.set_opacity(0.35)
            elif float(o.get("opacity", 1.0)) < 1:
                a.set_opacity(float(o.get("opacity", 1.0)))
            a.set_info(title=APP_NAME)
            a.update()
        self.mutate(fn, f"{'Highlighter' if highlighter else 'Pen'} (p.{idx + 1})")

    # -- pictures: signatures, stamps, images ---------------------------
    def begin_place_image(self, png_bytes, aspect=None, repeat=None, kind="stamp"):
        """kind 'stamp': signature / stamp with the stamp settings (size, rotation, repeat).
        kind 'picture': an ordinary picture: upright, its own size; click, or drag a box to size it."""
        self.place_repeat = repeat
        self.place_kind = kind
        self._begin_place_image(png_bytes)
        if kind == "picture":
            self.message.emit("Click where the picture goes, or drag a box for its size. Esc cancels.")

    def _begin_place_image(self, png_bytes):
        img = QImage.fromData(png_bytes)
        if img.isNull():
            return
        self.pending_image = img.convertToFormat(QImage.Format_ARGB32)
        self.new_angle()
        self.ghost = None
        self.set_tool("image")
        self.message.emit("Click to stamp. Size/rotation: ribbon, or + - [ ] keys. Esc to finish.")

    def new_angle(self):
        """Pick the angle for the next stamp: the set angle plus a random wobble, like a real hand stamp."""
        o = self.opts()
        if getattr(self, "place_kind", "stamp") == "picture":
            self.stamp_angle = 0.0
            return
        j = float(o.get("stamp_jitter", 0))
        self.stamp_angle = float(o.get("stamp_angle", 0)) + (random.uniform(-j, j) if j else 0.0)

    def _stamp_geometry(self, cx, cy, width_pt=None):
        """The rotated picture and the page rectangle (view coordinates) it will cover when centred at cx, cy."""
        img = self.pending_image
        if width_pt is None and getattr(self, "place_kind", "stamp") == "picture":
            # natural size at 150 dpi, at most 60 % of the page
            pw, ph = self.page_sizes[self.current_page()] if self.page_sizes else (595, 842)
            width_pt = min(img.width() * 72 / 150, pw * 0.6, ph * 0.6 * img.width() / max(1, img.height()))
        w_pt = width_pt or float(self.opts().get("stamp_w", 40.0)) / eng.PT_MM
        rot = img.transformed(QTransform().rotate(self.stamp_angle), Qt.SmoothTransformation) if abs(self.stamp_angle) > 0.05 else img
        k = w_pt / img.width()
        rw, rh = rot.width() * k, rot.height() * k
        return rot, pymupdf.Rect(cx - rw / 2, cy - rh / 2, cx + rw / 2, cy + rh / 2)

    def commit_image(self, idx, p0, p1=None, width_pt=None):
        if self.pending_image is None:
            return
        rot, rect = self._stamp_geometry(p0[0], p0[1], width_pt)
        from dialogs import png_bytes
        data = png_bytes(rot)
        rect_un = rect * self.doc[idx].derotation_matrix
        R = self.total_rotation(idx)
        keep = bool(self.opts().get("stamp_repeat", True)) if self.place_repeat is None else self.place_repeat
        if keep:
            self.new_angle()
        else:
            self.set_tool(None)
            self.pending_image = None

        def fn(doc):
            doc[idx].insert_image(rect_un, stream=data, rotate=R, keep_proportion=True, overlay=True)
        self.mutate(fn, f"Signature / stamp / image (p.{idx + 1})")
        if not keep:     # select it, so it can be moved and resized right away
            self.set_tool("objects")
            self.select_image_at(idx, rect)
        for w in self.pages:
            w.update()

    # -- text: add, edit, delete, redact --------------------------------
    @staticmethod
    def _put_text(pg, rect, text, size=12, color=(0, 0, 0), bold=False, italic=False, family="sans-serif",
                  nowrap=False, rotate=0, font=None, direction="auto", align="auto", digits="auto"):
        """font: name of an installed font family to embed (None = built-in generic family).
        direction: auto / rtl / ltr.  align: auto / left / center / right / justify.
        digits: auto (keep as typed) / western (123) / arabic (١٢٣)."""
        text = convert_digits(text, digits)
        rtl = is_rtl(text) if direction == "auto" else direction == "rtl"
        arch, face = None, ""
        if font:
            path = find_font_file(font, bold, italic)
            if path:
                try:
                    arch = pymupdf.Archive()
                    arch.add(Path(path).read_bytes(), "uf.ttf")
                    face = '@font-face { font-family: "UF"; src: url(uf.ttf); } '
                    family, bold, italic = '"UF"', False, False     # the file already is the right variant
                except Exception:
                    arch, face = None, ""
        body = html.escape(text).replace("\n", "<br>")
        if rtl and align in ("left", "right"):     # MuPDF mirrors left/right inside right-to-left paragraphs
            align = "right" if align == "left" else "left"
        al = "" if align in ("auto", None) else f' style="text-align:{align}"'
        body = f'<p dir="{"rtl" if rtl else "ltr"}"{al}>{body}</p>'
        c = tuple(round(v * 255) for v in color)
        css = (f"{face}p {{ margin:0; font-size:{size}pt; color: rgb{c}; font-family:{family}; "
               f"font-weight:{'bold' if bold else 'normal'}; font-style:{'italic' if italic else 'normal'}; "
               f"{'white-space:nowrap;' if nowrap else ''} }}")
        pg.insert_htmlbox(rect, body, css=css, scale_low=0, rotate=rotate, **({'archive': arch} if arch else {}))

    def _box_for(self, idx, anchor, text, size, rtl, limit=None):
        """A rectangle (screen orientation) big enough for the new text, grown away from the anchor edge."""
        pr = self.doc[idx].rect
        lines = text.split("\n")
        need_w = max(len(l) for l in lines) * size * 0.6 + 6
        w = max(anchor.width, min(need_w, pr.width - 40))
        h = max(anchor.height, len(lines) * size * 1.4) + size * 0.3
        if rtl:
            x1 = anchor.x1
            x0 = max(pr.x0 + 10, x1 - w)
            if limit is not None:
                x0 = min(max(x0, limit), anchor.x0)
        else:
            x0 = anchor.x0
            x1 = min(pr.x1 - 10, x0 + w)
            if limit is not None:
                x1 = max(min(x1, limit), anchor.x1)
        y0 = anchor.y0 - size * 0.1
        return pymupdf.Rect(x0, y0, x1, y0 + h)

    def add_text(self, idx, pt, text, size=12, color=(0, 0, 0), bold=False, italic=False):
        rtl = is_rtl(text)
        width = max(80, min(320, self.page_sizes[idx][0] - 20))
        per_line = max(1, int(width / (size * 0.5)))
        rows = sum(max(1, -(-len(l) // per_line)) for l in text.split("\n"))
        x, y = pt.x(), pt.y()
        anchor = pymupdf.Rect(x - width if rtl else x, y, x if rtl else x + width, y + size * 1.5 * rows)
        box = self._box_for(idx, anchor, text, size, rtl)
        box_un = box * self.doc[idx].derotation_matrix
        R = self.total_rotation(idx)

        def fn(doc):
            self._put_text(doc[idx], box_un, text, size, color, bold, italic, rotate=R)
        self.mutate(fn, f"Add text (p.{idx + 1})")

    def edit_selection(self, new_text, style=None, move_rect=None):
        if not self.has_selection():
            return
        style = style or {}
        idx, un_rects = self.selection_rects()
        _, view_rects = self.selection_rects(view=True)
        un_union = pymupdf.Rect(min(r.x0 for r in un_rects), min(r.y0 for r in un_rects),
                                max(r.x1 for r in un_rects), max(r.y1 for r in un_rects))
        union = pymupdf.Rect(min(r.x0 for r in view_rects), min(r.y0 for r in view_rects),
                             max(r.x1 for r in view_rects), max(r.y1 for r in view_rects))
        rtl = is_rtl(new_text)
        # nearest neighbouring word on the same line: never write over it
        ws = self.words(idx)
        limit = None
        for w in ws:
            if any(pymupdf.Rect(w[:4]).intersects(r) for r in view_rects):
                continue
            if w[3] <= union.y0 + 1 or w[1] >= union.y1 - 1:
                continue
            if not rtl and w[0] >= union.x1 - 0.5:
                limit = w[0] - 3 if limit is None else min(limit, w[0] - 3)
            elif rtl and w[2] <= union.x0 + 0.5:
                limit = w[2] + 3 if limit is None else max(limit, w[2] + 3)
        R = self.total_rotation(idx)

        def style_and_fill(pg):
            return self._span_style(pg, un_union)

        def _unused(pg):
            size, color, bold, italic, family = 11.0, (0, 0, 0), False, False, "sans-serif"
            got = False
            for b in pg.get_text("dict", clip=un_union).get("blocks", []):
                for ln in b.get("lines", []):
                    for sp in ln["spans"]:
                        if not got and sp["text"].strip():
                            got = True
                            size = max(4.0, round(sp["size"], 1))
                            c = sp["color"]
                            color = (((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255)
                            f = sp["flags"]
                            bold = bool(f & 16) or "bold" in sp["font"].lower()
                            italic = bool(f & 2) or "italic" in sp["font"].lower()
                            fn = sp["font"].lower()
                        if any(k in fn for k in ("helv", "arial", "sans", "calibri", "verdana", "tahoma", "segoe")):
                            family = "sans-serif"
                        elif any(k in fn for k in ("cour", "mono", "consol")):
                            family = "monospace"
                        elif any(k in fn for k in ("times", "serif", "roman", "georgia", "cambria")):
                            family = "serif"
                        else:
                            family = "monospace" if f & 8 else ("serif" if f & 4 else "sans-serif")
            fill = (1, 1, 1)
            if pg.rotation == 0:  # match the paper colour (e.g. coloured table cells)
                try:
                    x = max(pg.mediabox.x0, un_union.x0 - 1)
                    y = max(pg.mediabox.y0, un_union.y0 - 1)
                    px = pg.get_pixmap(clip=pymupdf.Rect(x, y, x + 2, y + 2), alpha=False).pixel(0, 0)
                    fill = tuple(v / 255 for v in px[:3])
                except Exception:
                    pass
            return size, color, bold, italic, family, fill

        # style is read before the change; the box is computed in screen orientation
        box_holder = {}

        def fn(doc):
            pg = doc[idx]
            size, color, bold, italic, family, fill = style_and_fill(pg)
            size = style.get('size', size)
            color = style.get('color', color)
            bold = style.get('bold', bold)
            italic = style.get('italic', italic)
            for r in un_rects:
                h = min(r.width, r.height) if R in (90, 270) else r.height
                pad = h * 0.08
                rr = pymupdf.Rect(r.x0, r.y0 + pad, r.x1, r.y1 - pad) if R in (0, 180) else \
                    pymupdf.Rect(r.x0 + pad, r.y0, r.x1 - pad, r.y1)
                pg.add_redact_annot(rr, fill=fill)
            pg.apply_redactions(images=0, graphics=0)
            if move_rect is not None:      # the user placed / resized the box by hand
                box = pymupdf.Rect(move_rect.x(), move_rect.y(), move_rect.x() + move_rect.width() + 2,
                                   move_rect.y() + move_rect.height() * 1.3 + size) & self.doc[idx].rect
                wrap = False
            else:
                box = self._box_for(idx, union, new_text, size, rtl, limit)
                wrap = True
            box_un = box * self.doc_derot(idx)
            self._put_text(pg, box_un, new_text, size, color, bold, italic, family, nowrap=wrap, rotate=R,
                           font=style.get("font"), direction=style.get("dir", "auto"),
                           align=style.get("align", "auto"), digits=style.get("digits", "auto"))
        self._derot_cache = {idx: self.doc[idx].derotation_matrix}
        self.mutate(fn, f"Edit text (p.{idx + 1})")

    @staticmethod
    def _span_style(pg, un_union):
        size, color, bold, italic, family = 11.0, (0, 0, 0), False, False, "sans-serif"
        got = False
        for b in pg.get_text("dict", clip=un_union).get("blocks", []):
            for ln in b.get("lines", []):
                for sp in ln["spans"]:
                    if not got and sp["text"].strip():
                        got = True
                        size = max(4.0, round(sp["size"], 1))
                        c = sp["color"]
                        color = (((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255)
                        f = sp["flags"]
                        bold = bool(f & 16) or "bold" in sp["font"].lower()
                        italic = bool(f & 2) or "italic" in sp["font"].lower()
                        fn = sp["font"].lower()
                        if any(k in fn for k in ("helv", "arial", "sans", "calibri", "verdana", "tahoma", "segoe")):
                            family = "sans-serif"
                        elif any(k in fn for k in ("cour", "mono", "consol")):
                            family = "monospace"
                        elif any(k in fn for k in ("times", "serif", "roman", "georgia", "cambria")):
                            family = "serif"
                        else:
                            family = "monospace" if f & 8 else ("serif" if f & 4 else "sans-serif")
        fill = (1, 1, 1)
        if pg.rotation == 0:  # match the paper colour (e.g. coloured table cells)
            try:
                x = max(pg.mediabox.x0, un_union.x0 - 1)
                y = max(pg.mediabox.y0, un_union.y0 - 1)
                px = pg.get_pixmap(clip=pymupdf.Rect(x, y, x + 2, y + 2), alpha=False).pixel(0, 0)
                fill = tuple(v / 255 for v in px[:3])
            except Exception:
                pass
        return size, color, bold, italic, family, fill

    # -- inline (direct) editing ----------------------------------------
    def begin_inline_add(self, idx, pt):
        self.close_inline(True)
        o = self.opts()
        style = dict(size=float(o.get("text_size", 12)), color=tuple(o.get("text_color", (0, 0, 0))),
                     bold=bool(o.get("text_bold", False)), italic=bool(o.get("text_italic", False)),
                     family="sans-serif", font=o.get("text_font"), font_display=o.get("text_font"),
                     dir=o.get("text_dir", "auto"), align=o.get("text_align", "auto"), digits=o.get("text_digits", "auto"))
        pw = self.page_sizes[idx][0]
        w = min(280.0, max(120.0, pw - pt.x() - 12))
        x = min(pt.x(), pw - w - 6) if pt.x() + w > pw - 6 else pt.x()
        rect = QRectF(max(4.0, x), pt.y(), w, style["size"] * 1.6)
        self.inline = InlineEditor(self, idx, rect, "", style, "add", (1, 1, 1))

    def begin_inline_edit(self):
        if not self.has_selection():
            return False
        self.close_inline(True)
        idx, view_rects = self.selection_rects(view=True)
        _, un_rects = self.selection_rects()
        un_union = pymupdf.Rect(min(r.x0 for r in un_rects), min(r.y0 for r in un_rects),
                                max(r.x1 for r in un_rects), max(r.y1 for r in un_rects))
        union = pymupdf.Rect(min(r.x0 for r in view_rects), min(r.y0 for r in view_rects),
                             max(r.x1 for r in view_rects), max(r.y1 for r in view_rects))
        with self._base_rotation():
            size, color, bold, italic, family, fill = self._span_style(self.doc[idx], un_union)
        pw = self.page_sizes[idx][0]
        w = min(max(union.width + 30, 90.0), pw - union.x0 - 6)
        rect = QRectF(union.x0 - 1, union.y0, max(w, union.width), union.height)
        text = self.selected_text().replace("\n", " ")
        from PySide6.QtGui import QFontDatabase
        with self._base_rotation():
            fname = ""
            for b in self.doc[idx].get_text("dict", clip=un_union).get("blocks", []):
                for ln in b.get("lines", []):
                    for sp in ln["spans"]:
                        if not fname and sp["text"].strip():
                            fname = sp["font"]
        shown = guess_family(fname, QFontDatabase.families())
        style = dict(size=size, color=color, bold=bold, italic=italic, family=family, font=None, font_display=shown,
                     dir="auto", align="auto", digits=self.opts().get("text_digits", "auto"))
        self.inline = InlineEditor(self, idx, rect, text, style, "edit", fill)
        self.inline.sel = self.sel
        self.inline.sel_set = self.sel_set
        return True

    # -- notes written right on the page --
    def open_note(self, idx, xref):
        self.close_inline(True)
        pg = self.doc[idx]
        a = self._find_annot(pg, xref)
        if not a:
            return
        subj = a.info.get("subject", "")
        if subj.startswith((LABEL_TAG + "|", MEASURE_TAG + "|", COUNT_TAG + "|")):
            self.message.emit(a.info.get("content", ""))
            return
        r = (a.rect * pg.rotation_matrix).normalize()
        title = {pymupdf.PDF_ANNOT_FREE_TEXT: "Text box", pymupdf.PDF_ANNOT_TEXT: "Note"}.get(a.type[0], "Comment")
        self.note_popup = NotePopup(self, idx, r, a.info.get("content", ""), xref, title)

    def open_note_new(self, idx, pt):
        self.close_inline(True)
        r = pymupdf.Rect(pt.x(), pt.y(), pt.x() + 18, pt.y() + 18)
        self.note_popup = NotePopup(self, idx, r, "", None, "New note")
        self.note_popup.new_at = pt

    def close_note(self, commit=True):
        n = getattr(self, "note_popup", None)
        if n is None:
            return
        self.note_popup = None
        text, idx, xref = n.text(), n.idx, n.xref
        changed = text != (n.orig or "").strip()
        n.hide()
        n.deleteLater()
        if not commit:
            return
        if xref is None:
            if text:
                self.add_note(idx, n.new_at, text)
        elif changed:
            self.set_annot_content(idx, xref, text)

    def close_inline(self, commit=False):
        self.close_note(commit)
        e = self.inline
        if e is None:
            return
        self.inline = None
        try:
            if commit:
                e.apply()
        finally:
            e.cleanup()
            e.hide()
            e.deleteLater()

    def inline_apply(self, e, text, style, rect):
        """Called by the editor: write the typed text into the file."""
        o = self.opts()
        o["text_size"], o["text_color"] = style["size"], tuple(style["color"])
        o["text_bold"], o["text_italic"] = style["bold"], style["italic"]
        if style.get("font"):
            o["text_font"] = style["font"]
        o["text_dir"], o["text_align"] = style.get("dir", "auto"), style.get("align", "auto")
        o["text_digits"] = style.get("digits", "auto")
        text = text.rstrip()
        if not text.strip():
            return
        if e.mode == "edit" and not e.moved and text.strip() == (e.orig_text or "").strip() and \
                all(style.get(k) == e.orig_style.get(k) for k in ("size", "color", "bold", "italic", "font", "dir", "align")):
            return                                   # nothing was changed: leave the page as it is
        if e.mode == "edit":
            self.sel = e.sel
            self.sel_set = getattr(e, "sel_set", None)
            self.edit_selection(text, style, rect if e.moved else None)
        else:
            self.add_text_box(e.idx, rect, text, style)

    def add_text_box(self, idx, rect, text, style):
        size = style["size"]
        box = pymupdf.Rect(rect.x(), rect.y(), rect.x() + rect.width() + 2, rect.y() + rect.height() * 1.3 + size)
        pr = self.doc[idx].rect
        box = box & pr
        box_un = box * self.doc[idx].derotation_matrix
        R = self.total_rotation(idx)

        def fn(doc):
            self._put_text(doc[idx], box_un, text, size, style["color"], style["bold"], style["italic"], rotate=R,
                           font=style.get("font"), direction=style.get("dir", "auto"),
                           align=style.get("align", "auto"), digits=style.get("digits", "auto"))
        self.mutate(fn, f"Add text (p.{idx + 1})")

    def doc_derot(self, idx):
        """Derotation matrix for the screen orientation (valid while a change is being applied)."""
        return self._derot_cache[idx]

    def delete_selected_text(self, redact=False, color=(0, 0, 0)):
        """Delete the selected letters (nothing is painted in their place), or black / white them out for good."""
        if not self.has_selection():
            return
        idx, rects = self.selection_rects()
        label = ("Black out" if tuple(color) == (0, 0, 0) else "White out") if redact else "Delete text"

        def fn(doc):
            pg = doc[idx]
            for r in rects:
                pg.add_redact_annot(r, fill=tuple(color) if redact else None)
            if redact:
                pg.apply_redactions()
            else:
                pg.apply_redactions(images=0, graphics=0)
        self.mutate(fn, f"{label} (p.{idx + 1})")

    # ------------------------------------------------------------------
    # pages
    # ------------------------------------------------------------------
    def delete_pages(self, pages):
        self.mutate(lambda doc: doc.delete_pages(list(pages)),
                    "Delete page " + ", ".join(str(p + 1) for p in pages))

    def insert_blank(self, after_idx):
        w, h = self.doc[after_idx].mediabox.width, self.doc[after_idx].mediabox.height
        self.mutate(lambda doc: doc.new_page(after_idx + 1, width=w, height=h), f"Insert blank page after {after_idx + 1}")

    def insert_from_pdf(self, path, after_idx):
        def fn(doc):
            src = pymupdf.open(path)
            doc.insert_pdf(src, start_at=after_idx + 1)
            src.close()
        self.mutate(fn, f"Insert pages from {Path(path).name}")

    def rotate_pages(self, pages, degrees):
        def fn(doc):
            for i in pages:
                pg = doc[i]
                pg.set_rotation((pg.rotation + degrees) % 360)
        self.mutate(fn, f"Rotate page {', '.join(str(p + 1) for p in pages)} by {degrees}°")

    def move_page(self, idx, delta):
        n = len(self.doc)
        new = idx + delta
        if not 0 <= new < n:
            return False
        to = new + 1 if delta > 0 else new
        self.mutate(lambda doc: doc.move_page(idx, -1 if to >= n else to), f"Move page {idx + 1} to position {new + 1}")
        return True

    def add_bookmark(self, title, idx):
        def fn(doc):
            toc = doc.get_toc()
            toc.append([1, title, idx + 1])
            toc.sort(key=lambda t: t[2])
            doc.set_toc(toc)
        self.mutate(fn, f"Add bookmark '{title}'")

    # ------------------------------------------------------------------
    # layers
    # ------------------------------------------------------------------
    def layers(self):
        try:
            return self.doc.layer_ui_configs()
        except Exception:
            return []

    def set_layer(self, number, on):
        try:
            self.doc.set_layer_ui_config(number, 0 if on else 2)
        except Exception:
            return
        self.invalidate()

    # ------------------------------------------------------------------
    # search
    # ------------------------------------------------------------------
    def search_all(self, text, case=False, whole=False, limit=3000):
        results = []
        self.hits, self.hit_pos = [], -1
        if not (self.doc and text):
            self.invalidate()
            return results
        pat = re.compile((r"(?<!\w)" + re.escape(text) + r"(?!\w)") if whole else re.escape(text),
                         0 if case else re.IGNORECASE)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for i, pg in enumerate(self.doc):
                for r in pg.search_for(text):
                    rv = r * pg.rotation_matrix
                    ws = [w for w in self.words(i) if w[3] > rv.y0 and w[1] < rv.y1 and w[2] > rv.x0 - 1 and w[0] < rv.x1 + 1]
                    inside = " ".join(w[4] for w in ws)
                    if (case or whole) and not pat.search(inside):
                        continue
                    line = sorted([w for w in self.words(i) if w[3] > rv.y0 and w[1] < rv.y1], key=lambda w: w[0])
                    ctx = " ".join(w[4] for w in line)
                    k = ctx.lower().find(text.lower())
                    snippet = ctx[max(0, k - 30):k + len(text) + 40] if k >= 0 else ctx[:80]
                    results.append({"page": i, "rect": rv, "snippet": snippet.strip()})
                    self.hits.append((i, rv))
                    if len(results) >= limit:
                        break
                if len(results) >= limit:
                    break
        finally:
            QApplication.restoreOverrideCursor()
        self.invalidate()
        return results

    def hits_on(self, idx):
        return [(r, n == self.hit_pos) for n, (i, r) in enumerate(self.hits) if i == idx]

    def show_hit(self, n):
        if not 0 <= n < len(self.hits):
            return
        self.hit_pos = n
        i, r = self.hits[n]
        w = self.pages[i]
        self.verticalScrollBar().setValue(int(w.y() + r.y0 * self.zoom - self.viewport().height() / 3))
        self.horizontalScrollBar().setValue(max(0, int(w.x() + r.x0 * self.zoom - self.viewport().width() / 3)))
        for pw in self.pages:
            pw.update()

    def step_hit(self, direction):
        if not self.hits:
            return -1
        if self.hit_pos < 0:
            cur = self.current_page()
            pos = next((n for n, (i, _) in enumerate(self.hits) if i >= cur), 0)
            if direction < 0:
                pos = (pos - 1) % len(self.hits)
        else:
            pos = (self.hit_pos + direction) % len(self.hits)
        self.show_hit(pos)
        return pos

    # ------------------------------------------------------------------
    # markups list (all annotations, measurements included)
    # ------------------------------------------------------------------
    def list_markups(self):
        out = []
        if not self.doc:
            return out
        for i in range(len(self.doc)):
            pg = self.doc[i]
            for a in pg.annots():
                kind = a.type[1]
                if a.type[0] == pymupdf.PDF_ANNOT_POPUP:
                    continue
                info = a.info
                subj = info.get("subject", "")
                if subj.startswith(LABEL_TAG + "|"):
                    continue
                meas = None
                if subj.startswith(MEASURE_TAG + "|"):
                    parts = subj.split("|")
                    try:
                        meas = {"kind": parts[1], "value": float(parts[2]), "unit": parts[3]}
                    except Exception:
                        meas = None
                count = None
                if subj.startswith(COUNT_TAG + "|"):
                    count = subj.split("|")[1]
                r = a.rect * pg.rotation_matrix
                typ = ("Measure " + meas["kind"]) if meas else (f"Count: {count}" if count else kind)
                out.append({"page": i, "xref": a.xref, "type": typ, "count": count,
                            "content": info.get("content", ""), "meas": meas, "rect": r,
                            "date": info.get("modDate", "") or info.get("creationDate", "")})
        return out

    # ------------------------------------------------------------------
    # printing helpers
    # ------------------------------------------------------------------
    def to_base_clip(self, idx, rect_view):
        """A rectangle on the screen page -> the same area in the page as stored in the file (for printing)."""
        un = pymupdf.Rect(rect_view) * self.doc[idx].derotation_matrix
        with self._base_rotation():
            m = self.doc[idx].rotation_matrix
        return (un * m).normalize()

    def visible_clip(self):
        """(page, rectangle) of the current page area that is visible on screen."""
        if not self.pages:
            return None
        idx = self.current_page()
        w = self.pages[idx]
        x0 = self.horizontalScrollBar().value() - w.x()
        y0 = self.verticalScrollBar().value() - w.y()
        z = self.zoom
        r = pymupdf.Rect(x0 / z, y0 / z, (x0 + self.viewport().width()) / z, (y0 + self.viewport().height()) / z)
        r &= pymupdf.Rect(0, 0, *self.page_sizes[idx])
        if r.is_empty:
            return None
        return idx, self.to_base_clip(idx, r)

    # ------------------------------------------------------------------
    # count tool
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # objects: select lines, images, tables and markups; move, resize, rotate, delete, layers
    # ------------------------------------------------------------------
    RECT_ANNOTS = {pymupdf.PDF_ANNOT_SQUARE, pymupdf.PDF_ANNOT_CIRCLE, pymupdf.PDF_ANNOT_FREE_TEXT,
                   pymupdf.PDF_ANNOT_TEXT, pymupdf.PDF_ANNOT_STAMP}
    VERTEX_ANNOTS = {pymupdf.PDF_ANNOT_LINE, pymupdf.PDF_ANNOT_POLY_LINE, pymupdf.PDF_ANNOT_POLYGON,
                     pymupdf.PDF_ANNOT_INK}

    def objects(self, idx):
        o = self.objs_cache.get(idx)
        if o is None:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                o = vectors.PageObjects(self.doc, self.doc[idx])
            finally:
                QApplication.restoreOverrideCursor()
            self.objs_cache[idx] = o
            if o.truncated:
                self.message.emit("This page has very many objects; only the first part can be selected.")
        return o

    def _to_view(self, idx, r):
        return (pymupdf.Rect(r) * self.doc[idx].rotation_matrix).normalize()

    def _to_page(self, idx, r):
        return (pymupdf.Rect(r) * self.doc[idx].derotation_matrix).normalize()

    @staticmethod
    def _handles(vr):
        cx, cy = (vr.x0 + vr.x1) / 2, (vr.y0 + vr.y1) / 2
        return {"tl": vr.tl, "tr": vr.tr, "bl": vr.bl, "br": vr.br,
                "t": pymupdf.Point(cx, vr.y0), "b": pymupdf.Point(cx, vr.y1),
                "l": pymupdf.Point(vr.x0, cy), "r": pymupdf.Point(vr.x1, cy)}

    def _obj_cursor(self, idx, p):
        """Arrows over the handles, so it is clear what dragging there will do."""
        one = self._single(idx, ("image", "table", "annot"))
        tol = 7.0 / self.zoom
        if one:
            vr = self.item_view_rect(idx, one)
            if vr is not None:
                if one[0] in ("image", "table"):
                    rh = self._rot_handle(vr)
                    if abs(rh.x - p.x) <= tol * 1.3 and abs(rh.y - p.y) <= tol * 1.3:
                        return Qt.CrossCursor
                if self._can_resize(idx, one):
                    shapes = {"tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor, "tr": Qt.SizeBDiagCursor,
                              "bl": Qt.SizeBDiagCursor, "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor,
                              "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor}
                    for k, h in self._handles(vr).items():
                        if abs(h.x - p.x) <= tol and abs(h.y - p.y) <= tol:
                            return shapes[k]
        if self._in_selection(idx, p):
            return Qt.SizeAllCursor
        return self.page_cursor()

    def _rot_handle(self, vr):
        """The round handle above a picture / table: drag it to turn the object."""
        return pymupdf.Point((vr.x0 + vr.x1) / 2, vr.y0 - 24 / self.zoom)

    # -- markups (annotations) as objects --
    def annots_info(self, idx):
        pg = self.doc[idx]
        rm = pg.rotation_matrix
        out = []
        for a in pg.annots():
            t = a.type[0]
            if t == pymupdf.PDF_ANNOT_POPUP:
                continue
            subj = a.info.get("subject", "")
            if subj.startswith(LABEL_TAG + "|"):
                continue
            verts = []
            try:
                v = a.vertices
                if v and isinstance(v[0], (list, tuple)) and v and isinstance(v[0][0], (list, tuple)):
                    for stroke in v:
                        verts.append([pymupdf.Point(q) * rm for q in stroke])
                elif v:
                    verts.append([pymupdf.Point(q) * rm for q in v])
            except Exception:
                pass
            ours = subj.startswith((MEASURE_TAG + "|", COUNT_TAG + "|"))
            out.append({"xref": a.xref, "type": t, "rect": (a.rect * rm).normalize(), "verts": verts,
                        "movable": not ours and (t in self.RECT_ANNOTS or t in self.VERTEX_ANNOTS),
                        "resizable": not ours and t in self.RECT_ANNOTS and t != pymupdf.PDF_ANNOT_TEXT})
        return out

    def _pick_annot(self, idx, p, tol):
        best = None
        for info in self.annots_info(idx):
            r = info["rect"]
            if not (r.x0 - tol <= p.x <= r.x1 + tol and r.y0 - tol <= p.y <= r.y1 + tol):
                continue
            if info["type"] in self.VERTEX_ANNOTS and info["verts"]:
                d = min(vectors.seg_dist(p, a, b) for st in info["verts"] for a, b in zip(st, st[1:] or st))
                if d <= tol + 2:
                    best = info["xref"]
            else:
                best = info["xref"]
        return best

    def _annot(self, idx, xref):
        for info in self.annots_info(idx):
            if info["xref"] == xref:
                return info
        return None

    # -- selection helpers --
    # -- text (paragraphs) as objects --
    @staticmethod
    def _span_look(sp):
        c = sp["color"]
        f = sp["flags"]
        fn = sp["font"].lower()
        if any(k in fn for k in ("helv", "arial", "sans", "calibri", "verdana", "tahoma", "segoe")):
            family = "sans-serif"
        elif any(k in fn for k in ("cour", "mono", "consol")):
            family = "monospace"
        elif any(k in fn for k in ("times", "serif", "roman", "georgia", "cambria")):
            family = "serif"
        else:
            family = "monospace" if f & 8 else ("serif" if f & 4 else "sans-serif")
        return {"size": max(4.0, round(sp["size"], 1)),
                "color": (((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255),
                "bold": bool(f & 16) or "bold" in fn, "italic": bool(f & 2) or "italic" in fn,
                "family": family, "pdf_font": sp["font"]}

    def text_blocks(self, idx):
        """Paragraphs on the page: lines that sit under each other. Each keeps its lines (place, text, look),
        so a moved paragraph is written again line by line exactly as it was laid out."""
        key = ("b", idx, self.rot)
        if key not in self.words_cache:
            pg = self.doc[idx]
            rm = pg.rotation_matrix
            lines = []
            try:
                for bn, b in enumerate(pg.get_text("dict")["blocks"]):
                    if b.get("type") != 0:
                        continue
                    for ln in b["lines"]:
                        txt = "".join(sp["text"] for sp in ln["spans"]).rstrip()
                        if not txt.strip():
                            continue
                        sp = next(x for x in ln["spans"] if x["text"].strip())
                        lines.append({"bbox": pymupdf.Rect(ln["bbox"]), "text": txt, "block": bn,
                                      "flat": abs(ln["dir"][1]) < 1e-3 and ln["dir"][0] > 0,
                                      "look": self._span_look(sp)})
            except Exception:
                lines = []
            try:          # text inside a table belongs to the table
                tabs = [t["rect"] for t in self.objects(idx).tables if t.get("rect") is not None]
            except Exception:
                tabs = []
            if tabs:
                lines = [l for l in lines if not any(t.contains(pymupdf.Point((l["bbox"].x0 + l["bbox"].x1) / 2,
                                                                              (l["bbox"].y0 + l["bbox"].y1) / 2))
                                                     for t in tabs)]
            groups = []
            for ln in sorted(lines, key=lambda l: (l["bbox"].y0, l["bbox"].x0)):
                r = ln["bbox"]
                h = max(1.0, r.height)
                home = None
                for g in groups:
                    last = g["lines"][-1]["bbox"]
                    if g["block"] != ln["block"]:
                        continue
                    gap = r.y0 - last.y1
                    overlap = min(r.x1, last.x1) - max(r.x0, last.x0)
                    if -0.5 * h <= gap <= 0.8 * h and (overlap > 0 or abs(r.x0 - last.x0) < 3 or abs(r.x1 - last.x1) < 3):
                        home = g
                        break
                if home is None:
                    groups.append({"block": ln["block"], "lines": [ln]})
                else:
                    home["lines"].append(ln)
            self._native_text(idx, groups)
            out = []
            for g in groups:
                un = pymupdf.Rect(g["lines"][0]["bbox"])
                for ln in g["lines"][1:]:
                    un |= ln["bbox"]
                out.append({"rect": (un * rm).normalize(), "page_rect": un, "lines": g["lines"],
                            "text": "\n".join(l["text"] for l in g["lines"]),
                            "flat": all(l["flat"] for l in g["lines"]), "bts": g.get("bts")})
            out.sort(key=lambda t: (t["rect"].y0, t["rect"].x0))
            self.words_cache[key] = out
        return self.words_cache[key]

    def _native_text(self, idx, groups):
        """Find the text objects (BT…ET) in the page content that draw exactly one paragraph each. Those paragraphs
        are moved / deleted in the file itself – same font, same letters – instead of being typed again."""
        try:
            bts = self.objects(idx).bts
        except Exception:
            return
        grid = {}
        for gi, g in enumerate(groups):
            for li, ln in enumerate(g["lines"]):
                b = ln["bbox"]
                for k in range(int(b.y0 // 10) - 1, int(b.y1 // 10) + 2):
                    grid.setdefault(k, []).append((gi, li, b))
        mixed, own, hit = set(), {}, {}
        for j, bt in enumerate(bts):
            gs, ls = set(), set()
            for p in bt["starts"]:
                for gi, li, b in grid.get(int(p.y // 10), []):
                    if b.x0 - 2 <= p.x <= b.x1 + 2 and b.y0 - 1 <= p.y <= b.y1 + 1:
                        gs.add(gi)
                        ls.add((gi, li))
                        break
            if len(gs) == 1:
                gi = gs.pop()
                own.setdefault(gi, []).append(j)
                hit.setdefault(gi, set()).update(li for _, li in ls)
            elif len(gs) > 1:
                mixed |= gs
        for gi, g in enumerate(groups):
            if gi not in mixed and gi in own and len(hit[gi]) == len(g["lines"]):
                g["bts"] = own[gi]

    def _rewrite_lines(self, idx, pg, blocks, dvec):
        """Wipe these paragraphs and write each of their lines again, shifted by dvec (page space)."""
        R = self.total_rotation(idx)
        for tb in blocks:
            for ln in tb["lines"]:
                b = ln["bbox"]           # a thin strip through the middle: the line above / below stays untouched
                cy, hh = (b.y0 + b.y1) / 2, max(0.5, b.height * 0.12)
                pg.add_redact_annot(pymupdf.Rect(b.x0 + 0.3, cy - hh, b.x1 - 0.3, cy + hh), fill=None)
        pg.apply_redactions(images=0, graphics=0)
        if dvec is None:
            return
        try:
            from PySide6.QtGui import QFontDatabase
            installed = QFontDatabase.families()
        except Exception:
            installed = []
        for tb in blocks:
            for ln in tb["lines"]:
                lk = ln["look"]
                r = ln["bbox"]
                size = lk["size"]
                font = guess_family(lk["pdf_font"], installed) if installed else None
                if font and not find_font_file(font, lk["bold"], lk["italic"]):
                    font = None
                rtl = is_rtl(ln["text"])
                extra = r.width * 0.5 + size * 2
                y0 = r.y0 + dvec.y + size * 0.17 - 1          # the new line box sits a little higher than old glyphs
                if rtl:
                    box = pymupdf.Rect(r.x0 + dvec.x - extra, y0, r.x1 + dvec.x + 1, r.y1 + dvec.y + size)
                else:
                    box = pymupdf.Rect(r.x0 + dvec.x - 1, y0, r.x1 + dvec.x + extra, r.y1 + dvec.y + size)
                self._put_text(pg, box, ln["text"], size, lk["color"], lk["bold"], lk["italic"], lk["family"],
                               nowrap=True, rotate=R, font=font)

    def annots_cached(self, idx):
        key = ("a", idx)
        if key not in self.objs_cache:
            self.objs_cache[key] = self.annots_info(idx)
        return self.objs_cache[key]

    def item_view_rect(self, idx, item):
        kind, i = item
        if kind == "annot":
            info = next((x for x in self.annots_cached(idx) if x["xref"] == i), None)
            return info["rect"] if info else None
        if kind == "text":
            tb = self.text_blocks(idx)
            return tb[i]["rect"] if i < len(tb) else None
        rec = vectors.record(self.objects(idx), kind, i)
        return self._to_view(idx, rec["rect"]) if rec.get("rect") is not None else None

    def _single(self, idx, kinds=("image", "table", "annot", "text")):
        s = self.osel
        if s and s["page"] == idx and len(s["items"]) == 1 and s["items"][0][0] in kinds:
            return s["items"][0]
        return None

    def _single_image(self, idx):
        it = self._single(idx, ("image",))
        return it[1] if it else None

    def _can_resize(self, idx, item):
        if item[0] in ("image", "table"):
            return True
        if item[0] == "annot":
            info = next((x for x in self.annots_cached(idx) if x["xref"] == item[1]), None)
            return bool(info and info["resizable"])
        return False

    def _can_move(self, idx, item):
        if item[0] == "text":
            tb = self.text_blocks(idx)
            return item[1] < len(tb) and tb[item[1]]["flat"]
        if item[0] in ("image", "table", "path"):
            return True
        info = next((x for x in self.annots_cached(idx) if x["xref"] == item[1]), None)
        return bool(info and info["movable"])

    def all_items(self, idx, with_paths=False):
        """Everything that can be picked on the page (lines only when asked: a drawing has thousands)."""
        o = self.objects(idx)
        items = [("annot", a["xref"]) for a in self.annots_cached(idx)]
        items += [("table", i) for i in range(len(o.tables))]
        items += [("image", i) for i in range(len(o.images)) if not o.images[i].get("owner")]
        items += [("text", i) for i in range(len(self.text_blocks(idx)))]
        if with_paths:
            items += [("path", i) for i, p in enumerate(o.paths) if not p.get("owner")]
        return items

    def item_at(self, idx, p, with_paths=True):
        """Top object under the point p (view coordinates)."""
        tol = 4.0 / self.zoom
        ax = self._pick_annot(idx, p, tol)
        if ax:
            return ("annot", ax)
        o = self.objects(idx)
        pp = p * self.doc[idx].derotation_matrix
        for i in range(len(o.tables) - 1, -1, -1):
            r = o.tables[i]["rect"]
            if r and r.contains(pp):
                return ("table", i)
        for n, tb in enumerate(self.text_blocks(idx)):
            r = tb["rect"]
            if r.x0 - 1 <= p.x <= r.x1 + 1 and r.y0 - 1 <= p.y <= r.y1 + 1:
                return ("text", n)
        if with_paths:
            hit = vectors.pick(o, pp, tol)
            if hit:
                return hit
        else:
            for i in range(len(o.images) - 1, -1, -1):
                if o.images[i]["rect"].contains(pp):
                    return ("image", i)
        return None

    def sel_bounds(self, idx):
        s = self.osel
        if not s or s["page"] != idx:
            return None
        r = None
        o = self.objects(idx)
        rm = self.doc[idx].rotation_matrix
        for it in s["items"]:
            vr = self.item_view_rect(idx, it) if it[0] != "path" else (o.paths[it[1]]["rect"] * rm).normalize()
            if vr is not None:
                r = vr if r is None else r | vr
        return r

    def _in_selection(self, idx, p):
        s = self.osel
        if not s or s["page"] != idx:
            return False
        for it in s["items"]:
            if it[0] == "path":
                continue
            vr = self.item_view_rect(idx, it)
            if vr is not None and vr.x0 - 2 <= p.x <= vr.x1 + 2 and vr.y0 - 2 <= p.y <= vr.y1 + 2:
                return True
        return False

    # -- mouse in the Select objects tool --
    def _start_move(self, idx, p):
        b = self.sel_bounds(idx)
        if b is None:
            return
        items = [it for it in self.osel["items"] if self._can_move(idx, it)]
        if not items:
            return
        self.odrag = {"mode": "move", "page": idx, "items": items, "orig": b, "rect": b, "p0": p}
        self._grab_previews(idx, items)

    def _grab_previews(self, idx, items):
        """Pictures of the selected objects, drawn under the mouse while they are being moved (smooth)."""
        self._drag_pix = []
        z = self.zoom
        w = self.pages[idx]
        self._grabbing = True
        try:
            for it in items:
                if it[0] == "path":
                    continue
                vr = self.item_view_rect(idx, it)
                if vr is None:
                    continue
                pm = w.grab(QRect(int(vr.x0 * z) - 1, int(vr.y0 * z) - 1, int(vr.width * z) + 3, int(vr.height * z) + 3))
                self._drag_pix.append((vr, pm))
        finally:
            self._grabbing = False

    def obj_press(self, idx, pt, e):
        self.setFocus()
        p = pymupdf.Point(pt.x(), pt.y())
        tol_v = 7.0 / self.zoom
        shift = bool(e is not None and e.modifiers() & Qt.ShiftModifier)
        one = self._single(idx, ("image", "table", "annot"))
        if one and e is not None and one[0] in ("image", "table"):
            vr = self.item_view_rect(idx, one)
            rh = self._rot_handle(vr) if vr is not None else None
            if rh is not None and abs(rh.x - p.x) <= tol_v * 1.3 and abs(rh.y - p.y) <= tol_v * 1.3:
                c = pymupdf.Point((vr.x0 + vr.x1) / 2, (vr.y0 + vr.y1) / 2)
                self.odrag = {"mode": "rot", "page": idx, "items": [one], "orig": vr, "rect": vr, "p0": p,
                              "c": c, "a0": math.degrees(math.atan2(p.y - c.y, p.x - c.x)), "angle": 0.0}
                self._grab_previews(idx, [one])
                return
        if one and e is not None and self._can_resize(idx, one):
            vr = self.item_view_rect(idx, one)
            if vr is not None:
                for k, h in self._handles(vr).items():
                    if abs(h.x - p.x) <= tol_v and abs(h.y - p.y) <= tol_v:
                        self.odrag = {"mode": k, "page": idx, "items": [one], "orig": vr, "rect": vr, "p0": p}
                        self._grab_previews(idx, [one])
                        return
        if e is not None and not shift and self._in_selection(idx, p):
            self._start_move(idx, p)
            if self.odrag:
                self.odrag["click"] = self.item_at(idx, p)      # a click without a drag picks just this one
            return
        hit = self.item_at(idx, p)
        if hit:
            items = list(self.osel["items"]) if (shift and self.osel and self.osel["page"] == idx) else []
            if hit in items:
                items.remove(hit)
            else:
                items.append(hit)
            self.osel = {"page": idx, "items": items} if items else None
            if e is not None and not shift and items:
                self._start_move(idx, p)
        else:
            if not shift:
                self.osel = None
            if e is not None:
                self.draft = {"kind": "objbox", "page": idx, "pts": [(p.x, p.y), (p.x, p.y)]}
        self._obj_status()
        self.selectionChanged.emit()
        self.update_objbar()
        for w in self.pages:
            w.update()

    def obj_move(self, idx, pt, e, dragged):
        p = pymupdf.Point(pt.x(), pt.y())
        d = self.odrag
        if d and d["page"] == idx and dragged:
            o = d["orig"]
            if d["mode"] == "move":
                dx, dy = p.x - d["p0"].x, p.y - d["p0"].y
                if e is not None and e.modifiers() & Qt.ShiftModifier:      # Shift: only across or only down
                    dx, dy = (dx, 0) if abs(dx) >= abs(dy) else (0, dy)
                d["rect"] = pymupdf.Rect(o.x0 + dx, o.y0 + dy, o.x1 + dx, o.y1 + dy)
            elif d["mode"] == "rot":
                c = d["c"]
                a = math.degrees(math.atan2(p.y - c.y, p.x - c.x)) - d["a0"]
                a = (a + 180) % 360 - 180
                if e is not None and e.modifiers() & Qt.ShiftModifier:      # Shift: steps of 15°
                    a = round(a / 15) * 15
                elif min(abs(a - k) for k in (-180, -90, 0, 90, 180)) < 3:   # gentle pull to the right angles
                    a = min((-180, -90, 0, 90, 180), key=lambda k: abs(a - k))
                d["angle"] = a
                self.message.emit(f"{a:+.0f}°")
            elif d["mode"] in ("t", "b", "l", "r"):
                r = pymupdf.Rect(o)
                if d["mode"] == "l":
                    r.x0 = min(p.x, o.x1 - 3)
                elif d["mode"] == "r":
                    r.x1 = max(p.x, o.x0 + 3)
                elif d["mode"] == "t":
                    r.y0 = min(p.y, o.y1 - 3)
                else:
                    r.y1 = max(p.y, o.y0 + 3)
                d["rect"] = r
            else:
                fixed = {"tl": o.br, "tr": o.bl, "bl": o.tr, "br": o.tl}[d["mode"]]
                r = pymupdf.Rect(fixed, p).normalize()
                keep = d["items"][0][0] == "image" and not (e.modifiers() & Qt.ShiftModifier)
                if keep:          # pictures keep their proportions (Shift = free)
                    asp = o.width / max(1e-6, o.height)
                    w = max(r.width, r.height * asp)
                    h = w / asp
                    x0 = fixed.x if p.x >= fixed.x else fixed.x - w
                    y0 = fixed.y if p.y >= fixed.y else fixed.y - h
                    r = pymupdf.Rect(x0, y0, x0 + w, y0 + h)
                if r.width > 3 and r.height > 3:
                    d["rect"] = r
            if d["mode"] not in ("move", "rot"):
                self.message.emit(f"{d['rect'].width * eng.PT_MM:.1f} × {d['rect'].height * eng.PT_MM:.1f} mm")
            self.objbar_hide()
            self.pages[idx].update()
        elif self.draft and self.draft.get("kind") == "objbox" and self.draft["page"] == idx:
            self.draft["pts"][1] = (p.x, p.y)
            self.pages[idx].update()
        elif e is not None and not (e.buttons() & Qt.LeftButton):
            self.pages[idx].setCursor(self._obj_cursor(idx, p))
            h = self.item_at(idx, p, with_paths=False)
            if h != getattr(self, "_hover", None):
                self._hover = h
                self.pages[idx].update()

    def obj_release(self, idx, pt, e, dragged):
        d = self.odrag
        self.odrag = None
        self._drag_pix = []
        if d and d.get("click") and (not dragged or d["rect"] == d["orig"]) and len(d["items"]) > 1:
            self.osel = {"page": idx, "items": [d["click"]]}
            self._obj_status()
            self.selectionChanged.emit()
            self.update_objbar()
            for w in self.pages:
                w.update()
            return
        if d and dragged and d["mode"] == "rot":
            if abs(d.get("angle", 0)) > 0.2:
                self.rotate_item(d["page"], d["items"][0], d["angle"])
            else:
                self.update_objbar()
                self.pages[idx].update()
            return
        if d and dragged and d["rect"] != d["orig"]:
            if d["mode"] == "move":
                self.move_items(d["page"], d["items"], d["rect"].x0 - d["orig"].x0, d["rect"].y0 - d["orig"].y0)
            else:
                self.set_item_rect(d["page"], d["items"][0], d["rect"], d["orig"])
            return
        dr = self.draft
        if dr and dr.get("kind") == "objbox" and dr["page"] == idx:
            self.draft = None
            (x0, y0), (x1, y1) = dr["pts"]
            if abs(x1 - x0) > 2 / self.zoom or abs(y1 - y0) > 2 / self.zoom:
                crossing = x1 < x0                        # right-to-left = crossing, like AutoCAD
                vr = pymupdf.Rect(x0, y0, x1, y1).normalize()
                found = vectors.select_box(self.objects(idx), self._to_page(idx, vr), crossing)
                for it in self.all_items(idx):
                    if it[0] in ("annot", "text"):
                        r = self.item_view_rect(idx, it)
                        if r is not None and ((crossing and r.intersects(vr)) or vr.contains(r)):
                            found.append(it)
                keep = self.osel and self.osel["page"] == idx and e is not None and e.modifiers() & Qt.ShiftModifier
                items = list(self.osel["items"]) if keep else []
                for it in found:
                    if it not in items:
                        items.append(it)
                self.osel = {"page": idx, "items": items} if items else None
            self._obj_status()
            self.selectionChanged.emit()
        self.update_objbar()
        for w in self.pages:
            w.update()

    def select_all_objects(self, idx=None, with_paths=True):
        idx = self.current_page() if idx is None else idx
        items = self.all_items(idx, with_paths=with_paths)
        self.osel = {"page": idx, "items": items} if items else None
        self._obj_status()
        self.selectionChanged.emit()
        self.update_objbar()
        for w in self.pages:
            w.update()

    def nudge(self, dx, dy):
        """Arrow keys move the selection a little; the change is saved when the keys are let go."""
        s = self.osel
        if not s:
            return
        idx = s["page"]
        if not self.odrag:
            self._start_move(idx, pymupdf.Point(0, 0))
            if not self.odrag:
                return
        d = self.odrag
        d["rect"] = pymupdf.Rect(d["rect"].x0 + dx, d["rect"].y0 + dy, d["rect"].x1 + dx, d["rect"].y1 + dy)
        self.objbar_hide()
        self.pages[idx].update()
        if not hasattr(self, "_nudge_timer"):
            from PySide6.QtCore import QTimer
            self._nudge_timer = QTimer(self)
            self._nudge_timer.setSingleShot(True)
            self._nudge_timer.timeout.connect(self._nudge_commit)
        self._nudge_timer.start(650)

    def _nudge_commit(self):
        d = self.odrag
        self.odrag = None
        self._drag_pix = []
        if d and d["rect"] != d["orig"]:
            self.move_items(d["page"], d["items"], d["rect"].x0 - d["orig"].x0, d["rect"].y0 - d["orig"].y0)

    def _obj_status(self):
        s = self.osel
        if not s or not s["items"]:
            self.message.emit("Click an object to select it, or drag a box around several. Drag a selected object "
                              "to move it. Ctrl+A selects everything. Delete removes.")
            return
        o = self.objects(s["page"])
        from i18n import tr
        names = {k: tr(v) for k, v in {"path": "line(s)", "image": "picture(s)", "table": "table(s)",
                                       "annot": "markup(s)", "text": "text block(s)"}.items()}
        counts = {}
        for k, _ in s["items"]:
            counts[k] = counts.get(k, 0) + 1
        lays = sorted({o.layer_of(vectors.record(o, k, i)) or "–" for k, i in s["items"] if k in ("path", "image", "table")})
        txt = ", ".join(f"{n} {names[k]}" for k, n in counts.items())
        lay = f"   {tr('Layer:')} {', '.join(lays)}" if lays else ""
        self.message.emit(f"{tr('Selected:')} {txt}{lay}   – {tr('drag to move, arrows to nudge, Delete removes')}")

    def selection_kinds(self):
        s = self.osel
        return {k for k, _ in s["items"]} if s else set()

    def selected_layers(self):
        s = self.osel
        if not s:
            return {}
        o = self.objects(s["page"])
        out = {}
        for k, i in s["items"]:
            if k not in ("path", "image", "table"):
                continue
            ob = vectors.record(o, k, i)
            if ob["layer"]:
                out[ob["layer"]] = o.layer_of(ob)
        return out

    def paint_objects(self, idx, p):
        z = self.zoom
        s = self.osel
        rm = self.doc[idx].rotation_matrix
        sel = set(s["items"]) if s and s["page"] == idx else set()
        d = self.odrag if self.odrag and self.odrag["page"] == idx else None
        # every object gets a light dotted frame, so you can see what can be picked
        hint = QPen(QColor(90, 140, 220, 120), 1, Qt.DotLine)
        hov = getattr(self, "_hover", None)
        o_ = self.objects(idx)
        few = sum(1 for q in o_.paths if not q.get("owner")) <= 400      # a drawing has thousands of lines: skip them
        for it in self.all_items(idx, with_paths=few):
            if it in sel:
                continue
            vr = self.item_view_rect(idx, it)
            if vr is None:
                continue
            if it == hov:
                p.setPen(QPen(QColor(26, 115, 232, 200), 1.5))
                p.setBrush(QColor(26, 115, 232, 18))
            else:
                p.setPen(hint)
                p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(vr.x0 * z - 1.5, vr.y0 * z - 1.5, vr.width * z + 3, vr.height * z + 3))
        p.setBrush(Qt.NoBrush)
        if sel:
            o = self.objects(idx)
            pen = QPen(QColor(255, 120, 0, 210), 2.5)
            pen.setCapStyle(Qt.RoundCap)
            off = (0.0, 0.0)
            if d and d["mode"] == "move":
                off = (d["rect"].x0 - d["orig"].x0, d["rect"].y0 - d["orig"].y0)
            drawn = 0
            for item in s["items"]:
                k, i = item
                if k == "path" and drawn < 20000:
                    p.setPen(pen)
                    for a, b in o.paths[i]["segs"]:
                        a2, b2 = a * rm, b * rm
                        p.drawLine(QPointF((a2.x + off[0]) * z, (a2.y + off[1]) * z),
                                   QPointF((b2.x + off[0]) * z, (b2.y + off[1]) * z))
                        drawn += 1
                    continue
                vr = self.item_view_rect(idx, item)
                if vr is None or d:
                    continue
                p.setPen(QPen(QColor("#1A73E8"), 1.5, Qt.DashLine))
                p.drawRect(QRectF(vr.x0 * z - 2, vr.y0 * z - 2, vr.width * z + 4, vr.height * z + 4))
                if len(s["items"]) == 1 and self._can_resize(idx, item):
                    p.setPen(QPen(QColor("#1A73E8"), 1.5))
                    p.setBrush(QColor("white"))
                    for k, h in self._handles(vr).items():
                        if len(k) == 2:
                            p.drawRect(QRectF(h.x * z - 5, h.y * z - 5, 10, 10))
                        else:          # side handles: stretch in one direction
                            w_, h_ = (12, 6) if k in ("t", "b") else (6, 12)
                            p.drawRoundedRect(QRectF(h.x * z - w_ / 2, h.y * z - h_ / 2, w_, h_), 2, 2)
                    if item[0] in ("image", "table"):
                        rh = self._rot_handle(vr)
                        p.drawLine(QPointF(rh.x * z, rh.y * z + 6), QPointF(rh.x * z, vr.y0 * z - 2))
                        p.setBrush(QColor("#1A73E8"))
                        p.drawEllipse(QPointF(rh.x * z, rh.y * z), 6, 6)
                        p.setPen(QPen(QColor("white"), 1.4))
                        p.setBrush(Qt.NoBrush)
                        p.drawArc(QRectF(rh.x * z - 3.5, rh.y * z - 3.5, 7, 7), 30 * 16, 270 * 16)
                    p.setBrush(Qt.NoBrush)
        if d:
            # live preview: the objects themselves follow the mouse
            sx = d["rect"].width / max(1e-6, d["orig"].width)
            sy = d["rect"].height / max(1e-6, d["orig"].height)
            for vr, pm in getattr(self, "_drag_pix", []):
                p.fillRect(QRectF(vr.x0 * z, vr.y0 * z, vr.width * z, vr.height * z), QColor(255, 255, 255, 170))
            for vr, pm in (getattr(self, "_drag_pix", []) if d["mode"] == "rot" else []):
                c = d["c"]
                p.save()
                p.translate(c.x * z, c.y * z)
                p.rotate(d.get("angle", 0.0))
                p.setOpacity(0.9)
                p.drawPixmap(QRectF(-vr.width * z / 2 - 1, -vr.height * z / 2 - 1, vr.width * z + 3, vr.height * z + 3),
                             pm, QRectF(pm.rect()))
                p.setOpacity(1.0)
                p.setPen(QPen(QColor("#1A73E8"), 1.5, Qt.DashLine))
                p.drawRect(QRectF(-vr.width * z / 2, -vr.height * z / 2, vr.width * z, vr.height * z))
                p.restore()
                p.setPen(QColor("#1A73E8"))
                p.drawText(QPointF(c.x * z + 10, c.y * z), f"{d.get('angle', 0.0):+.0f}°")
            for vr, pm in (getattr(self, "_drag_pix", []) if d["mode"] != "rot" else []):
                nx = d["rect"].x0 + (vr.x0 - d["orig"].x0) * sx
                ny = d["rect"].y0 + (vr.y0 - d["orig"].y0) * sy
                tgt = QRectF(nx * z - 1, ny * z - 1, vr.width * sx * z + 3, vr.height * sy * z + 3)
                p.setOpacity(0.9)
                p.drawPixmap(tgt, pm, QRectF(pm.rect()))
                p.setOpacity(1.0)
            r = d["rect"]
            if d["mode"] != "rot":
                p.setPen(QPen(QColor("#1A73E8"), 1.5, Qt.DashLine))
                p.drawRect(QRectF(r.x0 * z - 2, r.y0 * z - 2, r.width * z + 4, r.height * z + 4))
            if d["mode"] not in ("move", "rot"):      # the size, right by the mouse
                lab = f"{r.width * eng.PT_MM:.0f} × {r.height * eng.PT_MM:.0f} mm"
                fm = p.fontMetrics()
                bw, bh = fm.horizontalAdvance(lab) + 10, fm.height() + 4
                bx, by = r.x1 * z + 8, r.y1 * z + 8
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(26, 115, 232, 230))
                p.drawRoundedRect(QRectF(bx, by, bw, bh), 4, 4)
                p.setPen(QColor("white"))
                p.drawText(QRectF(bx, by, bw, bh), Qt.AlignCenter, lab)
                p.setBrush(Qt.NoBrush)
        dr = self.draft
        if dr and dr.get("kind") == "objbox" and dr["page"] == idx:
            (x0, y0), (x1, y1) = dr["pts"]
            crossing = x1 < x0
            col = QColor(0, 160, 80) if crossing else QColor(26, 115, 232)
            p.setPen(QPen(col, 1.2, Qt.DashLine if crossing else Qt.SolidLine))
            c = QColor(col)
            c.setAlpha(35)
            p.setBrush(c)
            p.drawRect(QRectF(QPointF(x0 * z, y0 * z), QPointF(x1 * z, y1 * z)).normalized())
            p.setBrush(Qt.NoBrush)

    # -- the small floating bar over the selection --
    def update_objbar(self):
        s = self.osel
        if self.tool != "objects" or not s or not s["items"] or self.odrag:
            self.objbar_hide()
            return
        idx = s["page"]
        b = self.sel_bounds(idx)
        if b is None:
            self.objbar_hide()
            return
        from inline import ObjectBar
        bar = getattr(self, "objbar", None)
        if bar is None or bar.parent() is not self.pages[idx]:
            if bar is not None:
                bar.deleteLater()
            bar = self.objbar = ObjectBar(self, self.pages[idx])
        bar.configure(idx, self.selection_kinds(), len(s["items"]))
        z = self.zoom
        page = self.pages[idx]
        x = int(b.x0 * z)
        gap = 38 if self._single(idx, ("image", "table")) else 8      # keep the turning handle free
        y = int(b.y0 * z) - bar.height() - gap
        if y < 0:
            y = int(b.y1 * z) + 12
        x = max(0, min(x, page.width() - bar.width()))
        y = max(0, min(y, page.height() - bar.height()))
        bar.move(x, y)
        bar.show()
        bar.raise_()

    def objbar_hide(self):
        bar = getattr(self, "objbar", None)
        if bar is not None and not bar.dragging:          # never hide the bar while its Move grip is held
            bar.hide()

    # -- changing objects --
    def select_item_near(self, idx, kind, view_rect, add=False):
        """After a change, select the object of this kind that now covers view_rect."""
        best = None
        if kind == "text":
            cands = [(n, tb["rect"]) for n, tb in enumerate(self.text_blocks(idx))]
        elif kind == "annot":
            cands = [(a["xref"], a["rect"]) for a in self.annots_cached(idx)]
        elif kind == "path":
            rm = self.doc[idx].rotation_matrix
            cands = [(n, (pp["rect"] * rm).normalize()) for n, pp in enumerate(self.objects(idx).paths)]
        else:
            o = self.objects(idx)
            lst = o.images if kind == "image" else o.tables
            cands = [(i, self._to_view(idx, rec["rect"])) for i, rec in enumerate(lst) if rec.get("rect") is not None]
        if kind == "text":            # text is written again: pick the paragraph that covers most of the spot
            area = lambda r: max(0.0, r.width) * max(0.0, r.height)
            cands = [(k, r) for k, r in cands if area(r & view_rect) > 0.3 * min(area(r), area(view_rect))]
        for key, vr in cands:
            dd = abs(vr.x0 - view_rect.x0) + abs(vr.y0 - view_rect.y0) + abs(vr.x1 - view_rect.x1) + abs(vr.y1 - view_rect.y1)
            if best is None or dd < best[0]:
                best = (dd, key)
        if best and best[0] < (40 if kind == "text" else 12):
            items = list(self.osel["items"]) if (add and self.osel and self.osel["page"] == idx) else []
            if (kind, best[1]) not in items:
                items.append((kind, best[1]))
            self.osel = {"page": idx, "items": items}
            self._obj_status()
            self.selectionChanged.emit()
            self.update_objbar()
            for w in self.pages:
                w.update()

    def reselect(self, idx, wanted):
        """Select again, after a change, the objects now lying at these places [(kind, view_rect)] – fast for thousands."""
        rm = self.doc[idx].rotation_matrix
        o = self.objects(idx)
        cands = {}

        def cand(kind):
            if kind not in cands:
                if kind == "text":
                    lst = [(n, tb["rect"]) for n, tb in enumerate(self.text_blocks(idx))]
                elif kind == "annot":
                    lst = [(a["xref"], a["rect"]) for a in self.annots_cached(idx)]
                elif kind == "path":
                    lst = [(n, (pp["rect"] * rm).normalize()) for n, pp in enumerate(o.paths) if not pp.get("owner")]
                else:
                    recs = o.images if kind == "image" else o.tables
                    lst = [(n, self._to_view(idx, r["rect"])) for n, r in enumerate(recs) if r.get("rect") is not None]
                exact = {}
                for key, r in lst:
                    exact.setdefault((round(r.x0), round(r.y0), round(r.x1), round(r.y1)), []).append(key)
                cands[kind] = (lst, exact)
            return cands[kind]
        items, used = [], set()
        for kind, r in wanted:
            lst, exact = cand(kind)
            pick = None
            for key in exact.get((round(r.x0), round(r.y0), round(r.x1), round(r.y1)), []):
                if (kind, key) not in used:
                    pick = key
                    break
            if pick is None and len(lst) < 2000:
                best = None
                for key, vr in lst:
                    if (kind, key) in used:
                        continue
                    if kind == "text":
                        ov = vr & r
                        if ov.is_empty or ov.width * ov.height < 0.3 * min(vr.width * vr.height, r.width * r.height):
                            continue
                    dd = abs(vr.x0 - r.x0) + abs(vr.y0 - r.y0) + abs(vr.x1 - r.x1) + abs(vr.y1 - r.y1)
                    if best is None or dd < best[0]:
                        best = (dd, key)
                if best and best[0] < (40 if kind == "text" else 12):
                    pick = best[1]
            if pick is not None:
                used.add((kind, pick))
                items.append((kind, pick))
        self.osel = {"page": idx, "items": items} if items else None
        self._obj_status()
        self.selectionChanged.emit()
        self.update_objbar()
        for w in self.pages:
            w.update()

    def place_picture(self, img, idx=None, center=None, width_pt=None):
        """Put a picture (QImage) on the page right away – at center (view units) or in the middle of what you see."""
        if img is None or img.isNull():
            return False
        if idx is None:
            idx = self.current_page()
        if center is None:
            pw = self.pages[idx]
            vc = self.viewport().rect().center()
            q = pw.mapFrom(self.viewport(), vc)
            W, H = self.page_sizes[idx]
            center = (min(max(q.x() / self.zoom, W * 0.2), W * 0.8), min(max(q.y() / self.zoom, H * 0.2), H * 0.8))
        self.pending_image = img.convertToFormat(QImage.Format_ARGB32)
        self.place_kind, self.place_repeat, self.stamp_angle = "picture", False, 0.0
        self.commit_image(idx, center, None, width_pt)
        return True

    def paste_picture(self):
        """Ctrl+V: a picture copied from anywhere (screenshot, Word, AutoCAD, a file in Explorer) goes on the page."""
        md = QApplication.clipboard().mimeData()
        img = None
        if md is not None and md.hasImage():
            img = QImage(md.imageData())
        elif md is not None and md.hasUrls():
            for u in md.urls():
                f = u.toLocalFile()
                if f.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")):
                    img = QImage(f)
                    break
        if img is None or img.isNull():
            self.message.emit("There is no picture on the clipboard.")
            return False
        w = None
        last = getattr(self, "_copied", None)
        center = None
        if last and last[1] is not None and (last[0] == img.cacheKey() or img.size() == last[2]):
            r = last[1]           # pasting what was copied here: same size, a little lower right
            if r is not None:
                w = r.width
                center = ((r.x0 + r.x1) / 2 + 12, (r.y0 + r.y1) / 2 + 12)
                self._copied = (last[0], pymupdf.Rect(r.x0 + 12, r.y0 + 12, r.x1 + 12, r.y1 + 12), last[2])
        return self.place_picture(img, center=center, width_pt=w)

    def copy_picture(self):
        """Ctrl+C on a selected picture: copy it, to paste it again here or anywhere else."""
        one = self.osel and self._single(self.osel["page"], ("image",))
        if not one:
            return False
        idx = self.osel["page"]
        rec = self.objects(idx).images[one[1]]
        try:
            pix = pymupdf.Pixmap(self.doc, rec["xref"])
            sm = 0
            try:
                sm = int(self.doc.xref_get_key(rec["xref"], "SMask")[1].split()[0])
            except Exception:
                sm = 0
            if sm:
                pix = pymupdf.Pixmap(pix, pymupdf.Pixmap(self.doc, sm))
            if pix.colorspace and pix.colorspace.n not in (1, 3):
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            img = QImage.fromData(pix.tobytes("png"))
        except Exception:
            vr = self.item_view_rect(idx, one)
            img = QImage.fromData(self.doc[idx].get_pixmap(clip=self._to_page(idx, vr), dpi=200).tobytes("png"))
        if img.isNull():
            return False
        try:       # turn / mirror it the way it looks on the page
            from PySide6.QtGui import QTransform
            o = self.objects(idx)
            M = rec["ctm"] * o.tm * self.doc[idx].rotation_matrix
            W, H = img.width(), img.height()
            t = QTransform(M.a / W, M.b / W, -M.c / H, -M.d / H, 0, 0)
            s = W / max(1e-6, math.hypot(M.a, M.b))
            t = t * QTransform.fromScale(s, s)
            if abs(t.m12()) > 1e-6 or abs(t.m21()) > 1e-6 or t.m11() < 0 or t.m22() < 0:
                img = img.convertToFormat(QImage.Format_ARGB32).transformed(t, Qt.SmoothTransformation)
        except Exception:
            pass
        QApplication.clipboard().setImage(img)
        self._copied = (img.cacheKey(), self.item_view_rect(idx, one), img.size())
        self.message.emit("Picture copied – Ctrl+V puts a copy on the page.")
        return True

    def fit_item(self, idx, item, how):
        """'width': as wide as the page (inside 10 mm margins); 'center': middle of the page; 'page': fit whole."""
        vr = self.item_view_rect(idx, item)
        if vr is None:
            return
        W, H = self.page_sizes[idx]
        m = 10 / eng.PT_MM
        if how == "center":
            dx, dy = (W - vr.width) / 2 - vr.x0, (H - vr.height) / 2 - vr.y0
            new = pymupdf.Rect(vr.x0 + dx, vr.y0 + dy, vr.x1 + dx, vr.y1 + dy)
        else:
            k = (W - 2 * m) / vr.width
            if how == "page" or vr.height * k > H - 2 * m:      # never taller than the page
                k = min(k, (H - 2 * m) / vr.height)
            w, h = vr.width * k, vr.height * k
            new = pymupdf.Rect((W - w) / 2, vr.y0 if how == "width" else (H - h) / 2, (W + w) / 2,
                               (vr.y0 if how == "width" else (H - h) / 2) + h)
            if new.y1 > H - m:
                new = pymupdf.Rect(new.x0, H - m - h, new.x1, H - m)
        self.set_item_rect(idx, item, new, vr)

    def select_image_at(self, idx, view_rect):
        self.select_item_near(idx, "image", view_rect)

    def _keep_tool(self):
        if self.tool != "objects":
            self.set_tool("objects")

    @staticmethod
    def _lines_present(pg, lines):
        """Which of these text lines still have letters on the page (one text read for all of them)."""
        try:
            words = [pymupdf.Rect(w[:4]) for w in pg.get_text("words")]
        except Exception:
            return [True] * len(lines)
        out = []
        for ln in lines:
            b = ln["bbox"]
            cy = (b.y0 + b.y1) / 2
            strip = pymupdf.Rect(b.x0 + 0.5, cy - 0.6, b.x1 - 0.5, cy + 0.6)
            out.append(any(w.intersects(strip) for w in words))
        return out

    def _guarded(self, doc, idx, o, action, records, protect):
        """Run a change of the page's own drawing instructions; if any text that must stay (protect) lost
        letters, put the instructions back exactly as they were and say so (False)."""
        pg = doc[idx]
        xrefs = {r["stream"] for r in records if r.get("stream")}
        saved = {x: doc.xref_stream(x) for x in xrefs}
        before = self._lines_present(pg, protect)
        action(doc)
        pg = doc[idx]
        after = self._lines_present(pg, protect)
        if any(b and not a for b, a in zip(before, after)):
            for x, data in saved.items():
                doc.update_stream(x, data)
            return False
        return True

    def _cut_text(self, pg, groups):
        """Remove whatever letters of these paragraphs are still there: a thin cut first, then a full one."""
        for full in (False, True):
            lines = [ln for tb in groups for ln in tb["lines"]]
            pres = self._lines_present(pg, lines)
            left = [ln["bbox"] for ln, p in zip(lines, pres) if p]
            if not left:
                return
            for b in left:
                if full:
                    pg.add_redact_annot(b, fill=None)
                else:
                    cy, hh = (b.y0 + b.y1) / 2, max(0.5, b.height * 0.2)
                    pg.add_redact_annot(pymupdf.Rect(b.x0 - 0.5, cy - hh, b.x1 + 0.5, cy + hh), fill=None)
            pg.apply_redactions(images=0, graphics=0)

    def move_items(self, idx, items, dx, dy):
        """Move several objects at once (lines, pictures, tables, markups and text) by dx, dy (view units)."""
        o = self.objects(idx)
        rm = self.doc[idx].rotation_matrix
        dm = self.doc[idx].derotation_matrix
        d_page = rm * pymupdf.Matrix(1, 0, 0, 1, dx, dy) * dm
        stream = [(k, i, d_page) for k, i in items if k in ("path", "image", "table")]
        annots = [i for k, i in items if k == "annot"]
        texts = []
        for k, i in items:
            if k == "text":
                tb = self.text_blocks(idx)[i]
                if tb.get("bts"):
                    stream += [("bt", j, d_page) for j in tb["bts"]]
                else:
                    texts.append(tb)
        new_rects = []
        for it in items:
            vr = self.item_view_rect(idx, it) if it[0] != "path" else (o.paths[it[1]]["rect"] * rm).normalize()
            if vr is not None:
                new_rects.append((it[0], pymupdf.Rect(vr.x0 + dx, vr.y0 + dy, vr.x1 + dx, vr.y1 + dy)))
        dvec = (pymupdf.Point(dx, dy) * dm) - (pymupdf.Point(0, 0) * dm)
        R = self.total_rotation(idx)

        native = [tb for k, i in items if k == "text" for tb in [self.text_blocks(idx)[i]] if tb.get("bts")]
        chosen = {id(tb) for tb in native} | {id(tb) for tb in texts}
        protect = [ln for tb in self.text_blocks(idx) if id(tb) not in chosen for ln in tb["lines"]]
        records = [vectors.record(o, k, i) for k, i, _ in stream]

        def fn(doc):
            fallback = []
            if stream:
                ok = self._guarded(doc, idx, o, lambda d: vectors.transform_many(d, o, stream), records, protect)
                if not ok:          # the file mixes these letters with others: move the rest, write the text again
                    rest = [s for s in stream if s[0] != "bt"]
                    if rest:
                        vectors.transform_many(doc, o, rest)
                    fallback = native
            pg = doc[idx]
            for x in annots:
                self._shift_annot(pg, x, dvec)
            if texts or fallback:
                self._rewrite_lines(idx, pg, texts + fallback, dvec)
        n = len(items)
        self.mutate(fn, f"Move {n} object(s) (p.{idx + 1})")
        self._keep_tool()
        self.reselect(idx, new_rects)
        if texts:
            self.message.emit("Some of the moved text was written again with a matching font.")

    def _shift_annot(self, pg, xref, d):
        """Move one markup by the page-space vector d."""
        a = self._find_annot(pg, xref)
        if not a:
            return
        t = a.type[0]
        subj = a.info.get("subject", "")
        if subj.startswith((MEASURE_TAG + "|", COUNT_TAG + "|")):
            return
        if t in self.RECT_ANNOTS:
            r = a.rect
            a.set_rect(pymupdf.Rect(r.x0 + d.x, r.y0 + d.y, r.x1 + d.x, r.y1 + d.y))
            a.update()
            return
        if t not in self.VERTEX_ANNOTS:
            return
        v = a.vertices
        col, border, ends, op, info = a.colors, a.border, a.line_ends, a.opacity, a.info
        pg.delete_annot(a)
        if t == pymupdf.PDF_ANNOT_INK:
            b = pg.add_ink_annot([[(q[0] + d.x, q[1] + d.y) for q in st] for st in v])
        elif t == pymupdf.PDF_ANNOT_LINE:
            b = pg.add_line_annot(pymupdf.Point(v[0]) + d, pymupdf.Point(v[1]) + d)
        elif t == pymupdf.PDF_ANNOT_POLYGON:
            b = pg.add_polygon_annot([(q[0] + d.x, q[1] + d.y) for q in v])
        else:
            b = pg.add_polyline_annot([(q[0] + d.x, q[1] + d.y) for q in v])
        self._copy_style(b, col, border, ends, op, info)

    def edit_text_block(self, idx, i):
        """Type over a paragraph right where it is."""
        tb = self.text_blocks(idx)[i]
        r = tb["rect"]
        hits = {n for n, c in enumerate(self.chars(idx)) if pymupdf.Rect(c[:4]).intersects(r) and
                r.contains(pymupdf.Point((c[0] + c[2]) / 2, (c[1] + c[3]) / 2))}
        if not hits:
            return
        self.osel = None
        self.objbar_hide()
        self.sel = (idx, min(hits), max(hits) + 1)
        self.sel_set = hits
        self.begin_inline_edit()

    def set_item_rect(self, idx, item, view_rect, orig=None):
        kind, i = item
        if kind == "table":
            rec = self.objects(idx).tables[i]
            spec = json.loads(rec["table"])
            self.place_table(idx, view_rect, spec, replace=item)
            return
        if kind == "annot":
            self._move_annot(idx, i, orig or self.item_view_rect(idx, item), view_rect)
            return
        o = self.objects(idx)
        new_page = self._to_page(idx, view_rect)

        def fn(doc):
            vectors.move_image(doc, o, i, new_page, kind)
        self.mutate(fn, f"Resize picture (p.{idx + 1})")
        self._keep_tool()
        self.select_item_near(idx, kind, view_rect)

    def set_image_rect(self, idx, i, view_rect):
        self.set_item_rect(idx, ("image", i), view_rect)

    def image_view_rect(self, idx, i):
        return self._to_view(idx, self.objects(idx).images[i]["rect"])

    def rotate_item(self, idx, item, degrees):
        """Turn a picture or table around its centre (any angle)."""
        kind, i = item
        o = self.objects(idx)
        rec = vectors.record(o, kind, i)
        vr = self._to_view(idx, rec["rect"])
        c = pymupdf.Point((vr.x0 + vr.x1) / 2, (vr.y0 + vr.y1) / 2)
        rv = pymupdf.Matrix(1, 0, 0, 1, -c.x, -c.y) * pymupdf.Matrix(degrees) * pymupdf.Matrix(1, 0, 0, 1, c.x, c.y)
        rm = self.doc[idx].rotation_matrix
        d_page = rm * rv * ~rm

        def fn(doc):
            vectors.transform_object(doc, o, kind, i, d_page)
        self.mutate(fn, f"Rotate picture {degrees:g}° (p.{idx + 1})")
        self._keep_tool()
        new = (vr * rv).normalize() if degrees % 90 == 0 else vr
        self.select_item_near(idx, kind, new)

    def flip_item(self, idx, item, horizontal=True):
        kind, i = item
        o = self.objects(idx)
        vr = self._to_view(idx, vectors.record(o, kind, i)["rect"])
        c = pymupdf.Point((vr.x0 + vr.x1) / 2, (vr.y0 + vr.y1) / 2)
        f = pymupdf.Matrix(-1, 0, 0, 1, 0, 0) if horizontal else pymupdf.Matrix(1, 0, 0, -1, 0, 0)
        rv = pymupdf.Matrix(1, 0, 0, 1, -c.x, -c.y) * f * pymupdf.Matrix(1, 0, 0, 1, c.x, c.y)
        rm = self.doc[idx].rotation_matrix
        d_page = rm * rv * ~rm

        def fn(doc):
            vectors.transform_object(doc, o, kind, i, d_page)
        self.mutate(fn, f"Mirror picture (p.{idx + 1})")
        self._keep_tool()
        self.select_item_near(idx, kind, vr)

    def opacity_item(self, idx, item, alpha):
        kind, i = item
        o = self.objects(idx)
        vr = self._to_view(idx, vectors.record(o, kind, i)["rect"])
        ok = {}

        def fn(doc):
            ok["v"] = vectors.set_opacity(doc, doc[idx], o, kind, i, alpha)
        self.mutate(fn, f"Picture opacity {alpha * 100:.0f} % (p.{idx + 1})")
        self._keep_tool()
        self.select_item_near(idx, kind, vr)

    def front_item(self, idx, item):
        kind, i = item
        o = self.objects(idx)
        vr = self._to_view(idx, vectors.record(o, kind, i)["rect"])
        if not vectors.record(o, kind, i).get("top"):
            self.message.emit("This picture is part of a group in the file and cannot be brought to front.")
            return

        def fn(doc):
            vectors.bring_to_front(doc, doc[idx], o, kind, i)
        self.mutate(fn, f"Bring to front (p.{idx + 1})")
        self._keep_tool()
        self.select_item_near(idx, kind, vr)

    def _move_annot(self, idx, xref, old_v, new_v):
        """Move / resize a markup (shape, line, arrow, pen stroke, note, text box)."""
        dm = self.doc[idx].derotation_matrix

        def fn(doc):
            pg = doc[idx]
            a = self._find_annot(pg, xref)
            if not a:
                return
            t = a.type[0]
            if t in self.RECT_ANNOTS:
                a.set_rect(self._to_page(idx, new_v))
                a.update()
                return
            # shapes with points: re-create them moved
            d = (pymupdf.Point(new_v.x0, new_v.y0) * dm) - (pymupdf.Point(old_v.x0, old_v.y0) * dm)
            v = a.vertices
            col, border, ends, op, info = a.colors, a.border, a.line_ends, a.opacity, a.info
            pg.delete_annot(a)
            if t == pymupdf.PDF_ANNOT_INK:
                b = pg.add_ink_annot([[(q[0] + d.x, q[1] + d.y) for q in st] for st in v])
            elif t == pymupdf.PDF_ANNOT_LINE:
                b = pg.add_line_annot(pymupdf.Point(v[0]) + d, pymupdf.Point(v[1]) + d)
            elif t == pymupdf.PDF_ANNOT_POLYGON:
                b = pg.add_polygon_annot([(q[0] + d.x, q[1] + d.y) for q in v])
            else:
                b = pg.add_polyline_annot([(q[0] + d.x, q[1] + d.y) for q in v])
            self._copy_style(b, col, border, ends, op, info)
        self.mutate(fn, f"Move markup (p.{idx + 1})")
        self._keep_tool()
        self._reselect_annot(idx, new_v)

    @staticmethod
    def _copy_style(b, col, border, ends, op, info):
        b.set_colors(stroke=col.get("stroke") or None, fill=col.get("fill") or None)
        dashes = border.get("dashes") or None
        b.set_border(width=border.get("width", 1) if border.get("width", -1) >= 0 else 1,
                     dashes=list(dashes) if dashes and dashes != -1 else None)
        if ends and any(ends):
            b.set_line_ends(*ends)
        if op is not None and op >= 0:
            b.set_opacity(op)
        b.set_info(content=info.get("content", ""), title=info.get("title", APP_NAME), subject=info.get("subject", ""))
        b.update()

    def _reselect_annot(self, idx, view_rect):
        best = None
        for info in self.annots_info(idx):
            r = info["rect"]
            d = abs(r.x0 - view_rect.x0) + abs(r.y0 - view_rect.y0)
            if best is None or d < best[0]:
                best = (d, info["xref"])
        if best:
            self.osel = {"page": idx, "items": [("annot", best[1])]}
            self._obj_status()
            self.selectionChanged.emit()
            for w in self.pages:
                w.update()

    def style_selection(self, style):
        """Change colour / width / line type / ends / fill / opacity of the selected markups."""
        s = self.osel
        if not s:
            return False
        xs = [i for k, i in s["items"] if k == "annot"]
        if not xs:
            return False
        idx = s["page"]

        def fn(doc):
            pg = doc[idx]
            for x in xs:
                a = self._find_annot(pg, x)
                if not a:
                    continue
                t = a.type[0]
                hl = t in (pymupdf.PDF_ANNOT_HIGHLIGHT, pymupdf.PDF_ANNOT_UNDERLINE, pymupdf.PDF_ANNOT_STRIKE_OUT,
                           pymupdf.PDF_ANNOT_SQUIGGLY)
                if t == pymupdf.PDF_ANNOT_FREE_TEXT or t == pymupdf.PDF_ANNOT_TEXT:
                    a.set_colors(stroke=style["color"])
                elif t in (pymupdf.PDF_ANNOT_SQUARE, pymupdf.PDF_ANNOT_CIRCLE, pymupdf.PDF_ANNOT_POLYGON):
                    a.set_colors(stroke=style["color"], fill=style["fill"] if style.get("fill") else None)
                elif t == pymupdf.PDF_ANNOT_LINE:
                    a.set_colors(stroke=style["color"], fill=style["color"] if (style.get("start", 0) in CLOSED_ENDS or
                                                                                 style.get("end", 0) in CLOSED_ENDS) else None)
                else:
                    a.set_colors(stroke=style["color"])
                if not hl and t not in (pymupdf.PDF_ANNOT_TEXT, pymupdf.PDF_ANNOT_FREE_TEXT):
                    a.set_border(width=style["width"], dashes=dash_array(style.get("dash"), style["width"]))
                if t in (pymupdf.PDF_ANNOT_LINE, pymupdf.PDF_ANNOT_POLY_LINE):
                    a.set_line_ends(style.get("start", 0), style.get("end", 0))
                a.set_opacity(style.get("opacity", 1.0))
                a.update()
        self.mutate(fn, f"Change style of {len(xs)} markup(s) (p.{idx + 1})")
        self._keep_tool()
        self.osel = {"page": idx, "items": [("annot", x) for x in xs]}
        for w in self.pages:
            w.update()
        return True

    def delete_selected_objects(self):
        s = self.osel
        if not s:
            return
        idx, items = s["page"], list(s["items"])
        o = self.objects(idx)
        xs = [i for k, i in items if k == "annot"]
        rest = [it for it in items if it[0] in ("path", "image", "table")]
        texts = []
        all_texts = [self.text_blocks(idx)[i] for k, i in items if k == "text"]
        for tb in all_texts:
            if tb.get("bts"):
                rest += [("bt", j) for j in tb["bts"]]
            else:
                texts.append(tb)

        chosen = {id(tb) for tb in all_texts}
        protect = [ln for tb in self.text_blocks(idx) if id(tb) not in chosen for ln in tb["lines"]]
        records = [vectors.record(o, k, i) for k, i in rest]

        def fn(doc):
            if rest:
                ok = self._guarded(doc, idx, o, lambda d: vectors.delete_objects(d, o, rest), records, protect)
                if not ok:          # letters of other text sat in the same pieces: delete the rest, cut the text
                    others = [r for r in rest if r[0] != "bt"]
                    if others:
                        vectors.delete_objects(doc, o, others)
            pg = doc[idx]
            for x in xs:
                a = self._find_annot(pg, x)
                if a:
                    subject = a.info.get("subject", "")
                    mid = subject.split("|")[-1] if subject.startswith((MEASURE_TAG + "|", COUNT_TAG + "|")) else None
                    pg.delete_annot(a)
                    if mid:
                        for b in list(pg.annots()):
                            if b.info.get("subject", "").split("|")[-1] == mid:
                                pg.delete_annot(b)
            if all_texts:            # whatever is left of the chosen text is cut out
                self._cut_text(pg, all_texts)
        self.mutate(fn, f"Delete {len(items)} object(s) (p.{idx + 1})")
        self.osel = None
        self.objbar_hide()
        self._obj_status()

    def delete_layer(self, ocg, name=""):
        """Delete everything on a layer, on all pages, and the layer itself."""
        objs = [self.objects(i) for i in range(len(self.doc))]

        def fn(doc):
            vectors.delete_layer(doc, objs, ocg)
        self.mutate(fn, f"Delete layer {name}".strip())
        self._restore(self.snapshot_bytes(), self._anchor())     # reload, so the layer list is read again
        self.layersChanged.emit()

    # ------------------------------------------------------------------
    # tables (kept in the file as one object, so they can be edited later)
    # ------------------------------------------------------------------
    def begin_table(self, spec):
        self.pending_table = spec
        self.set_tool("table")
        self.message.emit("Drag a box on the page where the table should go. Esc cancels.")

    def commit_table(self, idx, rect):
        spec = self.pending_table
        self.set_tool(None)
        self.pending_table = None
        if spec and rect.width >= 10 and rect.height >= 6:
            self.place_table(idx, rect, spec)

    @classmethod
    def draw_table(cls, pg, rect, spec):
        """Draw a table into rect of an upright page (used for a small one-page PDF that becomes the table)."""
        cells = spec["cells"]
        rows, cols = len(cells), len(cells[0])
        rtl = bool(spec.get("rtl"))
        colw = spec.get("colw") or [1] * cols
        colw = (list(colw) + [1] * cols)[:cols]
        tot = float(sum(colw)) or 1.0
        xs = [rect.x0]
        for c in (colw[::-1] if rtl else colw):
            xs.append(xs[-1] + rect.width * c / tot)
        weights = [max(1, max((str(c).count("\n") + 1) for c in row)) for row in cells]
        ys = [rect.y0]
        for wgt in weights:
            ys.append(ys[-1] + rect.height * wgt / sum(weights))
        lw = float(spec.get("width", 0.8))
        size = float(spec.get("size", 10))
        sh = pg.new_shape()
        if spec.get("header"):
            sh.draw_rect(pymupdf.Rect(rect.x0, ys[0], rect.x1, ys[1]))
            sh.finish(color=None, fill=tuple(spec.get("head_bg", (0.9, 0.9, 0.9))), width=0)
        sh.draw_rect(rect)
        for y in ys[1:-1]:
            sh.draw_line((rect.x0, y), (rect.x1, y))
        for x in xs[1:-1]:
            sh.draw_line((x, rect.y0), (x, rect.y1))
        sh.finish(color=tuple(spec.get("line", (0.2, 0.2, 0.2))), width=lw)
        sh.commit()
        for i in range(rows):
            for j in range(cols):
                t = str(cells[i][j] or "").strip()
                if not t:
                    continue
                jj = cols - 1 - j if rtl else j
                cr = pymupdf.Rect(xs[jj], ys[i], xs[jj + 1], ys[i + 1])
                pad = min(3.0, cr.width * 0.08)
                lines = t.count("\n") + 1
                th = min(cr.height - 2, size * 1.35 * lines)
                box = pymupdf.Rect(cr.x0 + pad, cr.y0 + (cr.height - th) / 2, cr.x1 - pad, cr.y0 + (cr.height + th) / 2)
                r2l = rtl or is_rtl(t)
                al = "center" if spec.get("align") == "center" else ("right" if r2l else "left")
                cls._put_text(pg, box, t, size, (0, 0, 0), bool(spec.get("header") and i == 0), False,
                              direction="rtl" if r2l else "ltr", align=al)

    def place_table(self, idx, view_rect, spec, replace=None):
        """Put (or re-put) a table. It is stored as one object with its data, for editing later."""
        vr = pymupdf.Rect(view_rect).normalize()
        tdoc = pymupdf.open()
        tp = tdoc.new_page(width=vr.width, height=vr.height)
        self.draw_table(tp, tp.rect, spec)
        rect_un = self._to_page(idx, vr)
        R = self.total_rotation(idx)
        o = self.objects(idx) if replace else None
        data = json.dumps(spec, ensure_ascii=False)
        rows, cols = len(spec["cells"]), len(spec["cells"][0])

        def fn(doc):
            if replace:
                vectors.delete_objects(doc, o, [replace])
            x = doc[idx].show_pdf_page(rect_un, tdoc, 0, rotate=R)
            doc.xref_set_key(x, "DATable", pymupdf.get_pdf_str(data))
        self.mutate(fn, f"{'Edit' if replace else 'Insert'} table {rows}×{cols} (p.{idx + 1})")
        tdoc.close()
        self.set_tool("objects")
        self.select_item_near(idx, "table", vr)

    def table_spec(self, idx, i):
        return json.loads(self.objects(idx).tables[i]["table"])

    def count_totals(self):
        tot = {}
        for m in self.list_markups():
            if m.get("count"):
                tot[m["count"]] = tot.get(m["count"], 0) + 1
        return tot

    def count_style(self, group):
        st = (self.opts().get("count_styles") or {}).get(group)
        return st or default_count_style(group)

    def commit_count(self, idx, pt):
        o = self.opts()
        group = (o.get("count_group") or "Item").strip() or "Item"
        style = self.count_style(group)
        col = tuple(style["color"])
        shape = style["shape"]
        k = self.count_totals().get(group, 0) + 1
        mid = uuid.uuid4().hex[:8]
        dm = self.doc[idx].derotation_matrix
        rad = float(o.get("count_size", 7.0))
        cx, cy = pt.x(), pt.y()
        R = self.total_rotation(idx)
        pts_v = symbol_points(shape, cx, cy, rad)
        lab_view = pymupdf.Rect(cx + rad + 1, cy - 6, cx + rad + 1 + 6 * len(str(k)) + 6, cy + 6)
        lab_un = lab_view * dm

        def fn(doc):
            pg = doc[idx]
            box = (pymupdf.Rect(cx - rad, cy - rad, cx + rad, cy + rad) * dm).normalize()
            if shape == "circle":
                a = pg.add_circle_annot(box)
                a.set_colors(stroke=col, fill=col)
            elif shape == "square":
                a = pg.add_rect_annot(box)
                a.set_colors(stroke=col, fill=col)
            elif shape in ("cross", "check"):
                a = pg.add_ink_annot([[tuple(pymupdf.Point(q) * dm) for q in st] for st in pts_v])
                a.set_colors(stroke=col)
                a.set_border(width=2.2)
            else:
                a = pg.add_polygon_annot([tuple(pymupdf.Point(q) * dm) for q in pts_v[0]])
                a.set_colors(stroke=col, fill=col)
            if shape not in ("cross", "check"):
                a.set_border(width=0.8)
                a.set_opacity(0.85)
            a.set_info(content=f"{group} #{k}", subject=f"{COUNT_TAG}|{group}|{mid}", title=APP_NAME)
            a.update()
            lab = pg.add_freetext_annot(lab_un, str(k), fontsize=8, fontname="helv", text_color=col,
                                        fill_color=(1, 1, 1), align=1, rotate=(360 - R) % 360)
            lab.set_info(subject=f"{LABEL_TAG}|{mid}", title=APP_NAME)
            lab.update()
        self.mutate(fn, f"Count {group} #{k} (p.{idx + 1})")
        self.message.emit(f"{group}: {k}")

    def count_legend_spec(self):
        """A table spec: symbol, item, number – for all counts in the file."""
        tot = self.count_totals()
        rows = [["", "Item", "Count"]]
        for g in sorted(tot):
            rows.append([SYMBOL_CHAR.get(self.count_style(g)["shape"], "●"), g, str(tot[g])])
        rows.append(["", "Total", str(sum(tot.values()))])
        return dict(cells=rows, header=True, rtl=False, size=10, line=(0.2, 0.2, 0.2), head_bg=(0.92, 0.85, 0.85),
                    width=0.8, align="center", colw=[1, 3, 1.5])

    def goto_rect(self, idx, rect):
        w = self.pages[idx]
        self.verticalScrollBar().setValue(int(w.y() + rect.y0 * self.zoom - self.viewport().height() / 3))
        self.horizontalScrollBar().setValue(max(0, int(w.x() + rect.x0 * self.zoom - self.viewport().width() / 3)))
