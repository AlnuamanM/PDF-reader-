"""The document view: tiled rendering (fast for huge drawings), text selection, drawing tools,
measurements, markup/editing operations and the undo history."""
import html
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
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QImage, QKeySequence, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF, QTransform)
from PySide6.QtWidgets import (QApplication, QInputDialog, QLineEdit, QScrollArea, QWidget)

import engineering as eng
from fontfiles import find_font_file, guess_family
from inline import InlineEditor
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
        v.tool_move(self.index, self._pt(e), e, self._dragged)

    def mouseReleaseEvent(self, e):
        v = self.viewer
        if self._pan:
            self._pan = None
            self.setCursor(v.page_cursor())
            return
        if e.button() == Qt.LeftButton and self._press is not None:
            v.tool_release(self.index, self._pt(e), e, self._dragged)
        self._press = None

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
        if self.tool:
            return Qt.CrossCursor
        return Qt.IBeamCursor

    def set_tool(self, tool):
        if self.inline:
            self.close_inline(True)
        tool = tool or None
        if tool == "select":
            tool = None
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
        if self.inline:
            self.close_inline(True)
        t = self.tool
        if t is None:
            self.sel_begin(idx, pt)
            return
        if t == "objects":
            self.obj_press(idx, pt, e)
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
            return
        if t == "objects":
            self.obj_move(idx, pt, e, dragged)
            return
        d = self.draft
        shift = bool(e.modifiers() & Qt.ShiftModifier)
        if t == "image":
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
            if not dragged:
                self.page_clicked(idx, pt)
            return
        if t == "objects":
            self.obj_release(idx, pt, e, dragged)
            return
        if t in CLICK_TOOLS:
            self.set_tool(None)
            if t == "note":
                self.requestNote.emit(idx, pt)
            else:
                self.begin_inline_add(idx, pt)
            return
        if t == "image":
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
        elif self.tool == "objects":
            i = self._single_image(idx)
            if i is not None:
                self.requestImageSize.emit(idx, i)

    def word_at(self, idx, pt, tol=2.0):
        for n, w in enumerate(self.words(idx)):
            if w[0] - tol <= pt.x() <= w[2] + tol and w[1] - tol <= pt.y() <= w[3] + tol:
                return n
        return None

    def select_word_at(self, idx, pt):
        n = self.word_at(idx, pt)
        if n is None:
            return False
        self.sel = (idx, n, n)
        self._anchor_word = (idx, n)
        self.pages[idx].update()
        self.selectionChanged.emit()
        return True

    def select_all_page(self, idx):
        ws = self.words(idx)
        if ws:
            self.sel = (idx, 0, len(ws) - 1)
            self.pages[idx].update()
            self.selectionChanged.emit()

    def keyPressEvent(self, e):
        if self.tool == "objects" and e.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.osel:
            self.delete_selected_objects()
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
            self.requestAnnot.emit(idx, xref)

    # ------------------------------------------------------------------
    # overlay painting (selection, search hits, drafts, snap marker)
    # ------------------------------------------------------------------
    def paint_overlays(self, idx, p):
        z = self.zoom
        theme = DARK if self.night else LIGHT
        for rect, current in self.hits_on(idx):
            col = QColor(255, 140, 0, 130) if current else QColor(255, 230, 0, 110)
            p.fillRect(QRectF(rect.x0 * z, rect.y0 * z, rect.width * z, rect.height * z), col)
        for w in self.selected_words(idx):
            p.fillRect(QRectF(w[0] * z, w[1] * z, (w[2] - w[0]) * z, (w[3] - w[1]) * z), QColor(*theme["select"]))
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
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setBrush(Qt.NoBrush)
        S = lambda q: QPointF(q[0] * z, q[1] * z)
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

    def _nearest(self, idx, pt):
        best, best_d = None, 1e18
        for n, w in enumerate(self.words(idx)):
            dx = max(w[0] - pt.x(), 0, pt.x() - w[2])
            dy = max(w[1] - pt.y(), 0, pt.y() - w[3])
            d = dx * dx + dy * dy * 4
            if d < best_d:
                best, best_d = n, d
        return best

    def clear_selection(self):
        old = self.sel
        self.sel = None
        self._anchor_word = None
        if old and old[0] < len(self.pages):
            self.pages[old[0]].update()
        self.selectionChanged.emit()

    def sel_begin(self, idx, pt):
        self.setFocus()
        self.clear_selection()
        n = self._nearest(idx, pt)
        self._anchor_word = None if n is None else (idx, n)

    def sel_extend(self, idx, pt):
        if self._anchor_word and self._anchor_word[0] == idx:
            n = self._nearest(idx, pt)
            if n is not None:
                self.sel = (idx, self._anchor_word[1], n)
                self.pages[idx].update()
                self.selectionChanged.emit()

    def has_selection(self):
        return bool(self.sel and self.selected_words(self.sel[0]))

    def selected_words(self, idx):
        if not self.sel or self.sel[0] != idx or idx >= len(self.pages):
            return []
        lo, hi = sorted(self.sel[1:])
        return self.words(idx)[lo:hi + 1]

    def selected_text(self):
        if not self.sel:
            return ""
        lines, last = [], None
        for w in self.selected_words(self.sel[0]):
            key = (w[5], w[6])
            if key != last:
                lines.append([])
                last = key
            lines[-1].append(w[4])
        return "\n".join(" ".join(l) for l in lines)

    def copy_selection(self):
        t = self.selected_text()
        if t:
            QApplication.clipboard().setText(t)
        return bool(t)

    def selection_rects(self, view=False):
        """Selected words merged per text line. `view` gives screen orientation, otherwise
        the page's real (unrotated) coordinates that annotations need."""
        idx = self.sel[0]
        dm = self.doc[idx].derotation_matrix
        lines = {}
        for w in self.selected_words(idx):
            r = pymupdf.Rect(w[:4])
            if not view:
                r = r * dm
            k = (w[5], w[6])
            if k in lines:
                o = lines[k]
                lines[k] = pymupdf.Rect(min(o.x0, r.x0), min(o.y0, r.y0), max(o.x1, r.x1), max(o.y1, r.y1))
            else:
                lines[k] = r
        return idx, list(lines.values())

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
            a = self._find_annot(doc[idx], xref)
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

        def fn(doc):
            pg = doc[idx]
            if kind in ("rect", "ellipse"):
                r = pymupdf.Rect(up[0], up[1]).normalize()
                a = pg.add_rect_annot(r) if kind == "rect" else pg.add_circle_annot(r)
                a.set_colors(stroke=col)
            else:
                a = pg.add_line_annot(up[0], up[1])
                a.set_colors(stroke=col)
                if kind == "arrow":
                    a.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_OPEN_ARROW)
            a.set_border(width=width)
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
            a.set_border(width=12 if highlighter else float(o["width"]))
            if highlighter:
                a.set_opacity(0.35)
            a.set_info(title=APP_NAME)
            a.update()
        self.mutate(fn, f"{'Highlighter' if highlighter else 'Pen'} (p.{idx + 1})")

    # -- pictures: signatures, stamps, images ---------------------------
    def begin_place_image(self, png_bytes, aspect=None, repeat=None):
        self.place_repeat = repeat
        self._begin_place_image(png_bytes)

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
        j = float(o.get("stamp_jitter", 0))
        self.stamp_angle = float(o.get("stamp_angle", 0)) + (random.uniform(-j, j) if j else 0.0)

    def _stamp_geometry(self, cx, cy, width_pt=None):
        """The rotated picture and the page rectangle (view coordinates) it will cover when centred at cx, cy."""
        img = self.pending_image
        w_pt = width_pt or float(self.opts().get("stamp_w", 40.0)) / eng.PT_MM
        rot = img.transformed(QTransform().rotate(self.stamp_angle), Qt.SmoothTransformation) if abs(self.stamp_angle) > 0.05 else img
        k = w_pt / img.width()
        rw, rh = rot.width() * k, rot.height() * k
        return rot, pymupdf.Rect(cx - rw / 2, cy - rh / 2, cx + rw / 2, cy + rh / 2)

    def commit_image(self, idx, p0, p1=None):
        if self.pending_image is None:
            return
        rot, rect = self._stamp_geometry(p0[0], p0[1])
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
        lo, hi = sorted(self.sel[1:])
        limit = None
        for w in ws[:lo] + ws[hi + 1:]:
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
        return True

    def close_inline(self, commit=False):
        e = self.inline
        if e is None:
            return
        self.inline = None
        try:
            if commit:
                e.apply()
        finally:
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
        if e.mode == "edit":
            self.sel = e.sel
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

    def delete_selected_text(self, redact=False):
        if not self.has_selection():
            return
        idx, rects = self.selection_rects()
        label = "Redact" if redact else "Delete text"

        def fn(doc):
            pg = doc[idx]
            for r in rects:
                pg.add_redact_annot(r, fill=(0, 0, 0) if redact else (1, 1, 1))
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
    # objects: select lines / images in the drawing, move & resize images, delete, layers
    # ------------------------------------------------------------------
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
        return {"tl": vr.tl, "tr": vr.tr, "bl": vr.bl, "br": vr.br}

    def _single_image(self, idx):
        s = self.osel
        if s and s["page"] == idx and len(s["items"]) == 1 and s["items"][0][0] == "image":
            return s["items"][0][1]
        return None

    def obj_press(self, idx, pt, e):
        self.setFocus()
        o = self.objects(idx)
        p = pymupdf.Point(pt.x(), pt.y())
        tol_v = 7.0 / self.zoom
        shift = bool(e is not None and e.modifiers() & Qt.ShiftModifier)
        i = self._single_image(idx)
        if i is not None and e is not None:
            vr = self._to_view(idx, o.images[i]["rect"])
            for k, h in self._handles(vr).items():
                if abs(h.x - p.x) <= tol_v and abs(h.y - p.y) <= tol_v:
                    self.odrag = {"mode": k, "page": idx, "i": i, "orig": vr, "rect": vr, "p0": p}
                    return
            if vr.contains(p):
                self.odrag = {"mode": "move", "page": idx, "i": i, "orig": vr, "rect": vr, "p0": p}
                return
        hit = vectors.pick(o, p * self.doc[idx].derotation_matrix, 4.0 / self.zoom)
        if hit:
            items = list(self.osel["items"]) if (shift and self.osel and self.osel["page"] == idx) else []
            if hit in items:
                items.remove(hit)
            else:
                items.append(hit)
            self.osel = {"page": idx, "items": items} if items else None
            if hit[0] == "image" and len(items) == 1 and e is not None:
                vr = self._to_view(idx, o.images[hit[1]]["rect"])
                self.odrag = {"mode": "move", "page": idx, "i": hit[1], "orig": vr, "rect": vr, "p0": p}
        else:
            if not shift:
                self.osel = None
            if e is not None:
                self.draft = {"kind": "objbox", "page": idx, "pts": [(p.x, p.y), (p.x, p.y)]}
        self._obj_status()
        for w in self.pages:
            w.update()

    def obj_move(self, idx, pt, e, dragged):
        p = pymupdf.Point(pt.x(), pt.y())
        d = self.odrag
        if d and d["page"] == idx and dragged:
            o = d["orig"]
            if d["mode"] == "move":
                dx, dy = p.x - d["p0"].x, p.y - d["p0"].y
                d["rect"] = pymupdf.Rect(o.x0 + dx, o.y0 + dy, o.x1 + dx, o.y1 + dy)
            else:
                fixed = {"tl": o.br, "tr": o.bl, "bl": o.tr, "br": o.tl}[d["mode"]]
                r = pymupdf.Rect(fixed, p).normalize()
                if not (e.modifiers() & Qt.ShiftModifier):          # keep proportions (Shift = free)
                    asp = o.width / max(1e-6, o.height)
                    w = max(r.width, r.height * asp)
                    h = w / asp
                    x0 = fixed.x if p.x >= fixed.x else fixed.x - w
                    y0 = fixed.y if p.y >= fixed.y else fixed.y - h
                    r = pymupdf.Rect(x0, y0, x0 + w, y0 + h)
                if r.width > 3 and r.height > 3:
                    d["rect"] = r
            self.message.emit(f"{d['rect'].width * eng.PT_MM:.1f} × {d['rect'].height * eng.PT_MM:.1f} mm")
            self.pages[idx].update()
        elif self.draft and self.draft.get("kind") == "objbox" and self.draft["page"] == idx:
            self.draft["pts"][1] = (p.x, p.y)
            self.pages[idx].update()

    def obj_release(self, idx, pt, e, dragged):
        d = self.odrag
        self.odrag = None
        if d and dragged and d["rect"] != d["orig"]:
            self.set_image_rect(d["page"], d["i"], d["rect"])
            return
        dr = self.draft
        if dr and dr.get("kind") == "objbox" and dr["page"] == idx:
            self.draft = None
            (x0, y0), (x1, y1) = dr["pts"]
            if abs(x1 - x0) > 2 / self.zoom or abs(y1 - y0) > 2 / self.zoom:
                crossing = x1 < x0                        # right-to-left = crossing, like AutoCAD
                r = self._to_page(idx, pymupdf.Rect(x0, y0, x1, y1))
                found = vectors.select_box(self.objects(idx), r, crossing)
                keep = self.osel and self.osel["page"] == idx and e is not None and e.modifiers() & Qt.ShiftModifier
                items = list(self.osel["items"]) if keep else []
                for it in found:
                    if it not in items:
                        items.append(it)
                self.osel = {"page": idx, "items": items} if items else None
            self._obj_status()
        for w in self.pages:
            w.update()

    def _obj_status(self):
        s = self.osel
        if not s or not s["items"]:
            self.message.emit("Click a line or image to select it. Drag a box: left→right = fully inside, "
                              "right→left = touching. Shift adds.")
            return
        o = self.objects(s["page"])
        n_img = sum(1 for k, _ in s["items"] if k == "image")
        n_line = len(s["items"]) - n_img
        lays = sorted({o.layer_of(o.paths[i] if k == "path" else o.images[i]) or "–" for k, i in s["items"]})
        parts = []
        if n_line:
            parts.append(f"{n_line} line(s)")
        if n_img:
            parts.append(f"{n_img} image(s)")
        self.message.emit(f"Selected: {', '.join(parts)}   Layer: {', '.join(lays)}   – Delete key removes them")

    def selected_layers(self):
        s = self.osel
        if not s:
            return {}
        o = self.objects(s["page"])
        out = {}
        for k, i in s["items"]:
            ob = o.paths[i] if k == "path" else o.images[i]
            if ob["layer"]:
                out[ob["layer"]] = o.layer_of(ob)
        return out

    def paint_objects(self, idx, p):
        z = self.zoom
        s = self.osel
        rm = self.doc[idx].rotation_matrix
        if s and s["page"] == idx:
            o = self.objects(idx)
            pen = QPen(QColor(255, 120, 0, 210), 2.5)
            pen.setCapStyle(Qt.RoundCap)
            drawn = 0
            for k, i in s["items"]:
                if k == "path" and drawn < 20000:
                    p.setPen(pen)
                    p.setBrush(Qt.NoBrush)
                    for a, b in o.paths[i]["segs"]:
                        a2, b2 = a * rm, b * rm
                        p.drawLine(QPointF(a2.x * z, a2.y * z), QPointF(b2.x * z, b2.y * z))
                        drawn += 1
                elif k == "image":
                    vr = self._to_view(idx, o.images[i]["rect"])
                    if self.odrag and self.odrag["i"] == i and self.odrag["page"] == idx:
                        vr = self.odrag["rect"]
                        p.fillRect(QRectF(vr.x0 * z, vr.y0 * z, vr.width * z, vr.height * z), QColor(26, 115, 232, 40))
                    p.setPen(QPen(QColor("#1A73E8"), 1.5, Qt.DashLine))
                    p.setBrush(Qt.NoBrush)
                    p.drawRect(QRectF(vr.x0 * z, vr.y0 * z, vr.width * z, vr.height * z))
                    if len(s["items"]) == 1:
                        p.setPen(QPen(QColor("#1A73E8"), 1.5))
                        p.setBrush(QColor("white"))
                        for h in self._handles(vr).values():
                            p.drawRect(QRectF(h.x * z - 5, h.y * z - 5, 10, 10))
                        p.setBrush(Qt.NoBrush)
        d = self.draft
        if d and d.get("kind") == "objbox" and d["page"] == idx:
            (x0, y0), (x1, y1) = d["pts"]
            crossing = x1 < x0
            col = QColor(0, 160, 80) if crossing else QColor(26, 115, 232)
            p.setPen(QPen(col, 1.2, Qt.DashLine if crossing else Qt.SolidLine))
            c = QColor(col)
            c.setAlpha(35)
            p.setBrush(c)
            p.drawRect(QRectF(QPointF(x0 * z, y0 * z), QPointF(x1 * z, y1 * z)).normalized())
            p.setBrush(Qt.NoBrush)

    def select_image_at(self, idx, view_rect):
        o = self.objects(idx)
        best = None
        for i, im in enumerate(o.images):
            vr = self._to_view(idx, im["rect"])
            d = abs(vr.x0 - view_rect.x0) + abs(vr.y0 - view_rect.y0) + abs(vr.x1 - view_rect.x1) + abs(vr.y1 - view_rect.y1)
            if best is None or d < best[0]:
                best = (d, i)
        if best and best[0] < 8:
            self.osel = {"page": idx, "items": [("image", best[1])]}
            self._obj_status()
            for w in self.pages:
                w.update()

    def set_image_rect(self, idx, i, view_rect):
        o = self.objects(idx)
        new_page = self._to_page(idx, view_rect)

        def fn(doc):
            vectors.move_image(doc, o, i, new_page)
        self.mutate(fn, f"Move / resize image (p.{idx + 1})")
        if self.tool != "objects":
            self.set_tool("objects")
        self.select_image_at(idx, view_rect)

    def image_view_rect(self, idx, i):
        return self._to_view(idx, self.objects(idx).images[i]["rect"])

    def delete_selected_objects(self):
        s = self.osel
        if not s:
            return
        idx, items = s["page"], list(s["items"])
        o = self.objects(idx)

        def fn(doc):
            vectors.delete_objects(doc, o, items)
        self.mutate(fn, f"Delete {len(items)} object(s) (p.{idx + 1})")
        self.osel = None
        self._obj_status()

    def delete_layer(self, ocg, name=""):
        """Delete everything on a layer, on all pages, and the layer itself."""
        objs = [self.objects(i) for i in range(len(self.doc))]

        def fn(doc):
            vectors.delete_layer(doc, objs, ocg)
        self.mutate(fn, f"Delete layer {name}".strip())
        self._restore(self.snapshot_bytes(), self._anchor())     # reload, so the layer list is read again
        self.layersChanged.emit()

    def begin_table(self, spec):
        self.pending_table = spec
        self.set_tool("table")
        self.message.emit("Drag a box on the page where the table should go. Esc cancels.")

    def commit_table(self, idx, rect):
        """rect: view coordinates. Lines are drawn as vectors, each cell's text is fitted into its cell."""
        spec = self.pending_table
        self.set_tool(None)
        self.pending_table = None
        if not spec or rect.width < 10 or rect.height < 6:
            return
        cells = spec["cells"]
        rows, cols = len(cells), len(cells[0])
        dm = self.doc[idx].derotation_matrix
        R = self.total_rotation(idx)
        rtl = spec.get("rtl")
        rh, cw = rect.height / rows, rect.width / cols
        lw = float(spec.get("width", 0.8))
        line, head_bg = tuple(spec["line"]), tuple(spec["head_bg"])
        size = float(spec["size"])

        def cell_rect(i, j):
            jj = cols - 1 - j if rtl else j
            return pymupdf.Rect(rect.x0 + jj * cw, rect.y0 + i * rh, rect.x0 + (jj + 1) * cw, rect.y0 + (i + 1) * rh)

        def fn(doc):
            pg = doc[idx]
            sh = pg.new_shape()
            if spec.get("header"):
                hr = pymupdf.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + rh) * dm
                sh.draw_rect(hr.normalize())
                sh.finish(color=None, fill=head_bg, width=0)
            sh.draw_rect((rect * dm).normalize())
            for i in range(1, rows):
                y = rect.y0 + i * rh
                sh.draw_line(pymupdf.Point(rect.x0, y) * dm, pymupdf.Point(rect.x1, y) * dm)
            for j in range(1, cols):
                x = rect.x0 + j * cw
                sh.draw_line(pymupdf.Point(x, rect.y0) * dm, pymupdf.Point(x, rect.y1) * dm)
            sh.finish(color=line, width=lw)
            sh.commit()
            for i in range(rows):
                for j in range(cols):
                    t = (cells[i][j] or "").strip()
                    if not t:
                        continue
                    cr = cell_rect(i, j)
                    pad = min(3.0, cw * 0.08)
                    # vertically centred: a box of one text height in the middle of the cell
                    lines = t.count("\n") + 1
                    th = min(cr.height - 2, size * 1.35 * lines)
                    box = pymupdf.Rect(cr.x0 + pad, cr.y0 + (cr.height - th) / 2, cr.x1 - pad, cr.y0 + (cr.height + th) / 2)
                    al = "center" if spec.get("align") == "center" else ("right" if (rtl or is_rtl(t)) else "left")
                    self._put_text(pg, box * dm, t, size, (0, 0, 0), bool(spec.get("header") and i == 0), False,
                                   rotate=R, direction="rtl" if (rtl or is_rtl(t)) else "ltr", align=al)
        self.mutate(fn, f"Table {rows}×{cols} (p.{idx + 1})")

    def count_totals(self):
        tot = {}
        for m in self.list_markups():
            if m.get("count"):
                tot[m["count"]] = tot.get(m["count"], 0) + 1
        return tot

    def commit_count(self, idx, pt):
        o = self.opts()
        group = (o.get("count_group") or "Item").strip() or "Item"
        col = tuple(o["color"])
        k = self.count_totals().get(group, 0) + 1
        mid = uuid.uuid4().hex[:8]
        c = pymupdf.Point(pt.x(), pt.y()) * self.doc[idx].derotation_matrix
        rad = 6.0
        R = self.total_rotation(idx)
        lab_view = pymupdf.Rect(pt.x() + 7, pt.y() - 6, pt.x() + 7 + 6 * len(str(k)) + 6, pt.y() + 6)
        lab_un = lab_view * self.doc[idx].derotation_matrix

        def fn(doc):
            pg = doc[idx]
            a = pg.add_circle_annot(pymupdf.Rect(c.x - rad, c.y - rad, c.x + rad, c.y + rad))
            a.set_colors(stroke=col, fill=col)
            a.set_opacity(0.55)
            a.set_border(width=1)
            a.set_info(content=f"{group} #{k}", subject=f"{COUNT_TAG}|{group}|{mid}", title=APP_NAME)
            a.update()
            lab = pg.add_freetext_annot(lab_un, str(k), fontsize=8, fontname="helv", text_color=col,
                                        fill_color=(1, 1, 1), align=1, rotate=(360 - R) % 360)
            lab.set_info(subject=f"{LABEL_TAG}|{mid}", title=APP_NAME)
            lab.update()
        self.mutate(fn, f"Count {group} #{k} (p.{idx + 1})")
        self.message.emit(f"{group}: {k}")

    def goto_rect(self, idx, rect):
        w = self.pages[idx]
        self.verticalScrollBar().setValue(int(w.y() + rect.y0 * self.zoom - self.viewport().height() / 3))
        self.horizontalScrollBar().setValue(max(0, int(w.x() + rect.x0 * self.zoom - self.viewport().width() / 3)))
