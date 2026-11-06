"""Simple PDF Reader - read, annotate, edit text, merge, delete pages, export to Word.
PySide6 + PyMuPDF.  Works on Windows (also runs on Linux/macOS for testing)."""
import html
import json
import os
import shutil
import sys
import tempfile
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path

# A windowed (--noconsole) build has no stdout/stderr; some libraries write to them.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

import pymupdf
from PySide6.QtCore import (QPointF, QRectF, QStandardPaths, Qt, QThread, QTimer,
                            QUrl, Signal)
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QIcon, QImage, QKeySequence,
                           QPainter, QPalette, QPixmap)
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMenu,
                               QMessageBox, QPlainTextEdit, QProgressDialog,
                               QPushButton, QScrollArea, QSpinBox, QToolBar,
                               QVBoxLayout, QWidget)

APP_NAME = "D&A PDF reader"
PAGE_GAP = 12
MIN_ZOOM, MAX_ZOOM = 0.2, 6.0

# ---- brand: colours taken from the D&A logo (red 136,15,18 = #880F12 and ink black) ----
LIGHT = dict(chrome="#F7F3F3", border="#E2D5D5", ink="#1B1717", muted="#9A8E8E", hover="#F1DEDE",
             viewer="#D8D4D4", accent="#880F12", accent_text="#FFFFFF", field="#FFFFFF",
             select=(136, 15, 18, 70), mark="mark.png", logo="logo.png")
DARK = dict(chrome="#1F1B1B", border="#3A3232", ink="#F0EBEB", muted="#8F8585", hover="#3A2A2B",
            viewer="#2A2626", accent="#E0545A", accent_text="#1A1111", field="#2A2626",
            select=(224, 84, 90, 95), mark="mark_dark.png", logo="logo_dark.png")


def asset(name):
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return str(base / "assets" / name)


def make_palette(t):
    p = QPalette()
    c = QColor
    p.setColor(QPalette.Window, c(t["chrome"]))
    p.setColor(QPalette.WindowText, c(t["ink"]))
    p.setColor(QPalette.Base, c(t["field"]))
    p.setColor(QPalette.AlternateBase, c(t["chrome"]))
    p.setColor(QPalette.Text, c(t["ink"]))
    p.setColor(QPalette.Button, c(t["chrome"]))
    p.setColor(QPalette.ButtonText, c(t["ink"]))
    p.setColor(QPalette.ToolTipBase, c(t["chrome"]))
    p.setColor(QPalette.ToolTipText, c(t["ink"]))
    p.setColor(QPalette.Highlight, c(t["accent"]))
    p.setColor(QPalette.HighlightedText, c(t["accent_text"]))
    p.setColor(QPalette.PlaceholderText, c(t["muted"]))
    p.setColor(QPalette.Link, c(t["accent"]))
    for role in (QPalette.ButtonText, QPalette.WindowText, QPalette.Text):
        p.setColor(QPalette.Disabled, role, c(t["muted"]))
    return p


def make_stylesheet(t):
    return f"""
QMainWindow, QStatusBar {{ background: {t['chrome']}; color: {t['ink']}; }}
QToolBar {{ background: {t['chrome']}; border: none; border-bottom: 1px solid {t['border']};
           spacing: 3px; padding: 3px 6px; }}
QToolBar QLabel {{ color: {t['ink']}; }}
QLabel#brandText {{ color: {t['accent']}; font-weight: 600; font-size: 13px; padding: 0 8px 0 6px; }}
QToolButton {{ color: {t['ink']}; background: transparent; border: 1px solid transparent;
              border-radius: 5px; padding: 4px 6px; }}
QToolButton:hover {{ background: {t['hover']}; border-color: {t['border']}; }}
QToolButton:pressed, QToolButton:checked {{ background: {t['accent']}; color: {t['accent_text']}; }}
QToolButton:disabled {{ color: {t['muted']}; }}
QLineEdit, QPlainTextEdit {{ background: {t['field']}; color: {t['ink']}; border: 1px solid {t['border']};
                            border-radius: 4px; padding: 2px 4px;
                            selection-background-color: {t['accent']}; selection-color: {t['accent_text']}; }}
QLineEdit:focus, QPlainTextEdit:focus {{ border: 1px solid {t['accent']}; }}
QPushButton {{ background: {t['field']}; color: {t['ink']}; border: 1px solid {t['border']};
              border-radius: 5px; padding: 5px 14px; }}
QPushButton:hover {{ border-color: {t['accent']}; color: {t['accent']}; }}
QPushButton:pressed {{ background: {t['accent']}; color: {t['accent_text']}; }}
QPushButton:disabled {{ color: {t['muted']}; }}
QDialog, QMessageBox, QProgressDialog, QInputDialog {{ background: {t['chrome']}; color: {t['ink']}; }}
QDialog QLabel, QMessageBox QLabel, QProgressDialog QLabel {{ color: {t['ink']}; }}
QListWidget {{ background: {t['field']}; color: {t['ink']}; border: 1px solid {t['border']}; }}
QListWidget::item:selected {{ background: {t['accent']}; color: {t['accent_text']}; }}
QMenu {{ background: {t['chrome']}; color: {t['ink']}; border: 1px solid {t['border']}; padding: 4px; }}
QMenu::item {{ padding: 5px 22px; border-radius: 4px; }}
QMenu::item:selected {{ background: {t['accent']}; color: {t['accent_text']}; }}
QMenu::item:disabled {{ color: {t['muted']}; }}
QMenu::separator {{ height: 1px; background: {t['border']}; margin: 4px 8px; }}
QToolTip {{ background: {t['chrome']}; color: {t['ink']}; border: 1px solid {t['border']}; padding: 3px; }}
QScrollBar:vertical {{ background: {t['chrome']}; width: 12px; margin: 0; }}
QScrollBar:horizontal {{ background: {t['chrome']}; height: 12px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {t['muted']}; border-radius: 5px; min-height: 30px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t['muted']}; border-radius: 5px; min-width: 30px; margin: 2px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: {t['accent']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
"""


def hidpi_pixmap(name, height):
    pm = QPixmap(asset(name))
    if pm.isNull():
        return pm
    pm = pm.scaledToHeight(int(height * 2), Qt.SmoothTransformation)
    pm.setDevicePixelRatio(2.0)
    return pm
MAX_UNDO = 10


def is_rtl(text):
    return any("֐" <= c <= "ࣿ" or "ﭐ" <= c <= "﻿" for c in text)


def parse_pages(text, n):
    """'2, 5-7' -> [1, 4, 5, 6]  (zero based). Raises ValueError on bad input."""
    out = set()
    for part in text.replace("،", ",").replace(" ", "").split(","):
        if not part:
            continue
        try:
            if "-" in part:
                a, b = (int(x) for x in part.split("-", 1))
                if a > b:
                    a, b = b, a
                nums = range(a, b + 1)
            else:
                nums = [int(part)]
        except ValueError:
            raise ValueError(f"Can't read '{part}'. Use numbers like 3 or 2,5-7")
        for p in nums:
            if p < 1 or p > n:
                raise ValueError(f"Page {p} is outside 1-{n}")
            out.add(p - 1)
    return sorted(out)


# --------------------------------------------------------------------------
# Saved state (last page, zoom, rotation per file + night mode)
# --------------------------------------------------------------------------
class Store:
    def __init__(self):
        base = Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation))
        base.mkdir(parents=True, exist_ok=True)
        self.path = base / "state.json"
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self.data = {}
        self.data.setdefault("files", {})

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def file_state(self, path):
        return self.data["files"].get(os.path.abspath(path), {})

    def set_file_state(self, path, state):
        files = self.data["files"]
        key = os.path.abspath(path)
        files.pop(key, None)
        files[key] = state
        while len(files) > 300:
            files.pop(next(iter(files)))

    def save(self):
        try:
            self.path.write_text(json.dumps(self.data), encoding="utf-8")
        except Exception:
            pass


# --------------------------------------------------------------------------
# One page on screen
# --------------------------------------------------------------------------
class PageWidget(QWidget):
    def __init__(self, viewer, index):
        super().__init__(viewer.container)
        self.viewer = viewer
        self.index = index
        self._press = None
        self._dragged = False
        self.setCursor(viewer.page_cursor())

    def paintEvent(self, _):
        v = self.viewer
        p = QPainter(self)
        p.drawPixmap(0, 0, v.page_pixmap(self.index))
        z = v.zoom
        for rect, current in v.hits_on(self.index):
            col = QColor(255, 140, 0, 130) if current else QColor(255, 230, 0, 110)
            p.fillRect(QRectF(rect.x0 * z, rect.y0 * z, rect.width * z, rect.height * z), col)
        for w in v.selected_words(self.index):
            p.fillRect(QRectF(w[0] * z, w[1] * z, (w[2] - w[0]) * z, (w[3] - w[1]) * z),
                       QColor(*(DARK if v.night else LIGHT)['select']))

    def _pt(self, e):
        z = self.viewer.zoom
        return QPointF(e.position().x() / z, e.position().y() / z)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.position()
            self._dragged = False
            self.viewer.sel_begin(self.index, self._pt(e))

    def mouseMoveEvent(self, e):
        if (e.buttons() & Qt.LeftButton) and self._press is not None:
            if not self._dragged and (e.position() - self._press).manhattanLength() > 4:
                self._dragged = True
            if self._dragged:
                self.viewer.sel_extend(self.index, self._pt(e))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._press is not None and not self._dragged:
            self.viewer.page_clicked(self.index, self._pt(e))
        self._press = None

    def contextMenuEvent(self, e):
        self.viewer.main.context_menu(self.index, self._pt(e), e.globalPos())


class Viewer(QScrollArea):
    def __init__(self, store):
        super().__init__()
        self.store = store
        self.main = None
        self.doc = None
        self.path = None
        self.zoom = 1.0
        self.rot = 0
        self.night = False
        self.tool = None        # None | "note" | "text"
        self.base_rot = []
        self.pages = []
        self.page_sizes = []
        self.cache = OrderedDict()
        self.words_cache = {}
        self.hits = []
        self.hit_pos = -1
        self.sel = None         # (page, first_word, last_word)
        self._anchor_word = None
        self.undo, self.redo = [], []
        self.modified = False
        self.on_page_changed = None
        self.on_modified = None
        self.on_sel_changed = None
        self.container = QWidget()
        self.setWidget(self.container)
        self.setWidgetResizable(False)
        self.setAlignment(Qt.AlignHCenter)
        self.verticalScrollBar().valueChanged.connect(self._scrolled)
        self.setFocusPolicy(Qt.StrongFocus)
        self.set_night(False)

    # ---------- document ----------
    def load(self, path, password=None):
        # Read into memory so the file on disk is never locked and can be overwritten by Save.
        data = Path(path).read_bytes()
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
        self.undo, self.redo, self.modified = [], [], False
        self.base_rot = [pg.rotation for pg in doc]
        st = self.store.file_state(path)
        self.rot = st.get("rot", 0)
        self._build_pages()
        self.apply_rotation(initial=True)
        if "zoom" in st:
            self.zoom = st["zoom"]
        else:
            self.fit_width(refresh=False)
        self.relayout()
        self.goto_page(st.get("page", 0))
        self._modified_changed()
        return True

    def close_doc(self):
        self.save_state()
        for w in self.pages:
            w.deleteLater()
        self.pages, self.cache, self.words_cache = [], OrderedDict(), {}
        self.hits, self.hit_pos, self.sel, self._anchor_word = [], -1, None, None
        if self.doc:
            self.doc.close()
        self.doc = None

    def save_state(self):
        if self.doc and self.path:
            self.store.set_file_state(self.path, {"page": self.current_page(), "zoom": self.zoom,
                                                  "rot": self.rot})

    def _build_pages(self):
        for w in self.pages:
            w.deleteLater()
        self.pages = []
        for i in range(len(self.doc)):
            w = PageWidget(self, i)
            w.show()
            self.pages.append(w)

    @contextmanager
    def _base_rotation(self):
        """Temporarily show pages with their real (file) rotation, e.g. for saving/editing."""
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
        self.cache.clear()
        self.words_cache.clear()
        self.clear_selection()
        self.hits, self.hit_pos = [], -1
        if not initial:
            self.relayout()
            self.goto_page(page)

    # ---------- editing core: undo / redo / save ----------
    def mutate(self, fn):
        """Run fn(doc) on the real document, with undo support."""
        anchor = self._anchor()
        snap = self.snapshot_bytes()
        try:
            with self._base_rotation():
                fn(self.doc)
        except Exception:
            self._restore(snap, anchor)
            raise
        self.undo.append(snap)
        if len(self.undo) > MAX_UNDO:
            self.undo.pop(0)
        self.redo.clear()
        self.modified = True
        self._refresh(anchor)
        self._modified_changed()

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
        self.cache.clear()
        self.words_cache.clear()
        self.hits, self.hit_pos = [], -1
        self.clear_selection()
        self.relayout()
        if anchor:
            self._restore_anchor(min(anchor[0], n - 1), anchor[1])
        for w in self.pages:
            w.update()
        self._scrolled()

    def undo_step(self):
        if self.undo:
            anchor = self._anchor()
            self.redo.append(self.snapshot_bytes())
            self._restore(self.undo.pop(), anchor)
            self.modified = True
            self._modified_changed()

    def redo_step(self):
        if self.redo:
            anchor = self._anchor()
            self.undo.append(self.snapshot_bytes())
            self._restore(self.redo.pop(), anchor)
            self.modified = True
            self._modified_changed()

    def save(self, path=None):
        path = path or self.path
        tmp = path + ".tmp"
        with self._base_rotation():
            self.doc.save(tmp, garbage=3, deflate=True)
        os.replace(tmp, path)
        self.path = path
        self.modified = False
        self._modified_changed()

    def _modified_changed(self):
        if self.on_modified:
            self.on_modified()

    # ---------- layout ----------
    def relayout(self):
        if not self.doc:
            return
        vw = self.viewport().width()
        z = self.zoom
        maxw = max(w for w, _ in self.page_sizes) * z
        total_w = max(vw, int(maxw) + 2 * PAGE_GAP)
        y = PAGE_GAP
        for w, (pw, ph) in zip(self.pages, self.page_sizes):
            wi, hi = int(pw * z), int(ph * z)
            w.setFixedSize(wi, hi)
            w.move((total_w - wi) // 2, y)
            y += hi + PAGE_GAP
        self.container.setFixedSize(total_w, y)
        self.container.update()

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

    # ---------- navigation ----------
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
        if self.on_page_changed and self.doc and self.pages:
            self.on_page_changed(self.current_page())

    # ---------- zoom ----------
    def set_zoom(self, z):
        if not self.doc:
            return
        z = max(MIN_ZOOM, min(MAX_ZOOM, z))
        if abs(z - self.zoom) < 1e-3:
            return
        anchor = self._anchor()
        self.zoom = z
        self.relayout()
        self._restore_anchor(*anchor)
        self._scrolled()

    def fit_width(self, refresh=True):
        if not self.doc:
            return
        avail = self.viewport().width() - 2 * PAGE_GAP - 2
        z = avail / max(w for w, _ in self.page_sizes)
        if refresh:
            self.set_zoom(z)
        else:
            self.zoom = max(MIN_ZOOM, min(MAX_ZOOM, z))

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.set_zoom(self.zoom * (1.1 if e.angleDelta().y() > 0 else 1 / 1.1))
            e.accept()
        else:
            super().wheelEvent(e)

    # ---------- rendering ----------
    def page_pixmap(self, idx):
        dpr = self.devicePixelRatioF()
        key = (idx, round(self.zoom, 3), self.rot, self.night, dpr)
        pm = self.cache.get(key)
        if pm is not None:
            self.cache.move_to_end(key)
            return pm
        pix = self.doc[idx].get_pixmap(matrix=pymupdf.Matrix(self.zoom * dpr, self.zoom * dpr), alpha=False)
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
        if self.night:
            img.invertPixels()
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(dpr)
        self.cache[key] = pm
        while len(self.cache) > 14:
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

    # ---------- tools / cursor ----------
    def page_cursor(self):
        return Qt.CrossCursor if self.tool else Qt.IBeamCursor

    def set_tool(self, tool):
        self.tool = tool
        for w in self.pages:
            w.setCursor(self.page_cursor())

    # ---------- text selection ----------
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
        if self.on_sel_changed:
            self.on_sel_changed()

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
                if self.on_sel_changed:
                    self.on_sel_changed()

    def has_selection(self):
        return bool(self.sel and self.selected_words(self.sel[0]))

    def selected_words(self, idx):
        if not self.sel or self.sel[0] != idx:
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

    def keyPressEvent(self, e):
        if e.matches(QKeySequence.Copy):
            self.copy_selection()
        else:
            super().keyPressEvent(e)

    def page_clicked(self, idx, pt):
        """Plain click (no drag): open an annotation under the cursor, or place a tool."""
        if self.tool:
            self.main.tool_click(idx, pt)
            return
        xref = self.annot_at(idx, pt)
        if xref:
            self.main.edit_annot(idx, xref)

    # ---------- annotations ----------
    def to_unrotated(self, idx, x, y):
        return pymupdf.Point(x, y) * self.doc[idx].derotation_matrix

    def annot_at(self, idx, pt):
        p = self.to_unrotated(idx, pt.x(), pt.y())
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
        self.mutate(fn)

    def delete_annot(self, idx, xref):
        def fn(doc):
            a = self._find_annot(doc[idx], xref)
            if a:
                doc[idx].delete_annot(a)
        self.mutate(fn)

    def selection_rects(self):
        """Selected words merged per text line, in the page's real (unrotated) coordinates."""
        idx = self.sel[0]
        dm = self.doc[idx].derotation_matrix
        lines = {}
        for w in self.selected_words(idx):
            r = pymupdf.Rect(w[:4]) * dm
            k = (w[5], w[6])
            if k in lines:
                o = lines[k]
                lines[k] = pymupdf.Rect(min(o.x0, r.x0), min(o.y0, r.y0), max(o.x1, r.x1), max(o.y1, r.y1))
            else:
                lines[k] = r
        return idx, list(lines.values())

    def annotate_selection(self, kind, note=None):
        if not self.has_selection():
            return
        idx, rects = self.selection_rects()

        def fn(doc):
            pg = doc[idx]
            quads = [r.quad for r in rects]
            if kind == "highlight":
                a = pg.add_highlight_annot(quads=quads)
            elif kind == "underline":
                a = pg.add_underline_annot(quads=quads)
                a.set_colors(stroke=(0.1, 0.3, 0.9))
            else:
                a = pg.add_strikeout_annot(quads=quads)
                a.set_colors(stroke=(0.9, 0.1, 0.1))
            if note:
                a.set_info(content=note)
            a.update()
        self.mutate(fn)

    def add_note(self, idx, pt, text):
        p = self.to_unrotated(idx, pt.x(), pt.y())

        def fn(doc):
            a = doc[idx].add_text_annot(p, text, icon="Note")
            a.set_info(title="Note")
            a.update()
        self.mutate(fn)

    # ---------- text insert / edit ----------
    @staticmethod
    def _put_text(pg, rect, text, size=12, color=(0, 0, 0), bold=False, italic=False, family="sans-serif",
                  nowrap=False):
        rtl = is_rtl(text)
        body = html.escape(text).replace("\n", "<br>")
        body = f'<p dir="rtl">{body}</p>' if rtl else f"<p>{body}</p>"
        c = tuple(round(v * 255) for v in color)
        css = (f"p {{ margin:0; font-size:{size}pt; color: rgb{c}; font-family:{family}; "
               f"font-weight:{'bold' if bold else 'normal'}; font-style:{'italic' if italic else 'normal'}; "
               f"{'white-space:nowrap;' if nowrap else ''} }}")
        pg.insert_htmlbox(rect, body, css=css, scale_low=0)

    @staticmethod
    def _box_for(pg, anchor_rect, text, size, rtl, limit=None):
        """Rectangle big enough for the new text, grown away from the anchor edge.
        `limit` is the x position of the nearest neighbouring word, so we never write over it."""
        mb = pg.mediabox
        lines = text.split("\n")
        need_w = max(len(l) for l in lines) * size * 0.6 + 6
        w = max(anchor_rect.width, min(need_w, mb.width - 40))
        h = max(anchor_rect.height, len(lines) * size * 1.4) + size * 0.3
        if rtl:
            x1 = anchor_rect.x1
            x0 = max(mb.x0 + 10, x1 - w)
            if limit is not None:
                x0 = min(max(x0, limit), anchor_rect.x0)
        else:
            x0 = anchor_rect.x0
            x1 = min(mb.x1 - 10, x0 + w)
            if limit is not None:
                x1 = max(min(x1, limit), anchor_rect.x1)
        y0 = anchor_rect.y0 - size * 0.1
        return pymupdf.Rect(x0, y0, x1, y0 + h)

    def add_text(self, idx, pt, text, size):
        if (self.base_rot[idx] + self.rot) % 360:
            raise ValueError("Rotate the page back to normal (press R until upright) before adding text.")
        p = self.to_unrotated(idx, pt.x(), pt.y())
        rtl = is_rtl(text)

        def fn(doc):
            pg = doc[idx]
            width = max(80, min(320, pg.mediabox.width - 20))
            per_line = max(1, int(width / (size * 0.5)))  # rough characters per line
            rows = sum(max(1, -(-len(l) // per_line)) for l in text.split("\n"))
            anchor = pymupdf.Rect(p.x - width if rtl else p.x, p.y, p.x if rtl else p.x + width,
                                  p.y + size * 1.5 * rows)
            self._put_text(pg, self._box_for(pg, anchor, text, size, rtl), text, size)
        self.mutate(fn)

    def edit_selection(self, new_text):
        if not self.has_selection():
            return
        idx, rects = self.selection_rects()
        union = pymupdf.Rect(min(r.x0 for r in rects), min(r.y0 for r in rects),
                             max(r.x1 for r in rects), max(r.y1 for r in rects))

        def fn(doc):
            pg = doc[idx]
            size, color, bold, italic, family = 11, (0, 0, 0), False, False, "sans-serif"
            got = False
            for b in pg.get_text("dict", clip=union).get("blocks", []):
                for ln in b.get("lines", []):
                    for sp in ln["spans"]:
                        if not got and sp["text"].strip():
                            got = True
                            size = max(4, round(sp["size"], 1))
                            c = sp["color"]
                            color = (((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255)
                            f = sp["flags"]
                            bold = bool(f & 16) or "bold" in sp["font"].lower()
                            italic = bool(f & 2) or "italic" in sp["font"].lower()
                            family = "monospace" if f & 8 else ("serif" if f & 4 else "sans-serif")
            fill = (1, 1, 1)
            if pg.rotation == 0:  # match the paper colour (e.g. coloured table cells)
                try:
                    x = max(pg.mediabox.x0, union.x0 - 1)
                    y = max(pg.mediabox.y0, union.y0 - 1)
                    px = pg.get_pixmap(clip=pymupdf.Rect(x, y, x + 2, y + 2), alpha=False).pixel(0, 0)
                    fill = tuple(v / 255 for v in px[:3])
                except Exception:
                    pass
            for r in rects:
                h = r.height
                pg.add_redact_annot(pymupdf.Rect(r.x0, r.y0 + h * 0.08, r.x1, r.y1 - h * 0.08), fill=fill)
            pg.apply_redactions(images=0, graphics=0)
            rtl = is_rtl(new_text)
            limit = None
            for w in pg.get_text("words"):
                nr = pymupdf.Rect(w[:4])
                if nr.y1 <= union.y0 + 1 or nr.y0 >= union.y1 - 1:
                    continue  # not on the same line(s)
                if not rtl and nr.x0 >= union.x1 - 0.5:
                    limit = nr.x0 - 3 if limit is None else min(limit, nr.x0 - 3)
                elif rtl and nr.x1 <= union.x0 + 0.5:
                    limit = nr.x1 + 3 if limit is None else max(limit, nr.x1 + 3)
            box = self._box_for(pg, union, new_text, size, rtl, limit)
            self._put_text(pg, box, new_text, size, color, bold, italic, family, nowrap=True)
        self.mutate(fn)

    # ---------- search ----------
    def search(self, text):
        self.hits, self.hit_pos = [], -1
        if self.doc and text:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                for i, pg in enumerate(self.doc):
                    for r in pg.search_for(text):
                        self.hits.append((i, r * pg.rotation_matrix))
            finally:
                QApplication.restoreOverrideCursor()
        for w in self.pages:
            w.update()
        return len(self.hits)

    def hits_on(self, idx):
        return [(r, n == self.hit_pos) for n, (i, r) in enumerate(self.hits) if i == idx]

    def step_hit(self, direction):
        if not self.hits:
            return
        if self.hit_pos < 0:
            cur = self.current_page()
            pos = next((n for n, (i, _) in enumerate(self.hits) if i >= cur), 0)
            if direction < 0:
                pos = (pos - 1) % len(self.hits)
            self.hit_pos = pos
        else:
            self.hit_pos = (self.hit_pos + direction) % len(self.hits)
        i, r = self.hits[self.hit_pos]
        w = self.pages[i]
        self.verticalScrollBar().setValue(int(w.y() + r.y0 * self.zoom - self.viewport().height() / 3))
        for pw in self.pages:
            pw.update()


# --------------------------------------------------------------------------
# Dialogs and background work
# --------------------------------------------------------------------------
class TextDialog(QDialog):
    def __init__(self, parent, title, label, text="", with_size=False, size=12):
        super().__init__(parent)
        self.setWindowTitle(title)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(label))
        self.edit = QPlainTextEdit(text)
        self.edit.setMinimumSize(420, 150)
        lay.addWidget(self.edit)
        self.spin = None
        if with_size:
            row = QHBoxLayout()
            row.addWidget(QLabel("Font size:"))
            self.spin = QSpinBox()
            self.spin.setRange(6, 96)
            self.spin.setValue(size)
            row.addWidget(self.spin)
            row.addStretch()
            lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.edit.setFocus()

    def result_values(self):
        return self.edit.toPlainText().strip("\n"), (self.spin.value() if self.spin else None)


class AnnotDialog(QDialog):
    SAVE, DELETE = 1, 2

    def __init__(self, parent, text):
        super().__init__(parent)
        self.setWindowTitle("Annotation")
        self.action = 0
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Note text:"))
        self.edit = QPlainTextEdit(text)
        self.edit.setMinimumSize(420, 150)
        lay.addWidget(self.edit)
        row = QHBoxLayout()
        b_save = QPushButton("Save")
        b_del = QPushButton("Delete annotation")
        b_cancel = QPushButton("Cancel")
        b_save.clicked.connect(lambda: self._done(self.SAVE))
        b_del.clicked.connect(lambda: self._done(self.DELETE))
        b_cancel.clicked.connect(self.reject)
        for b in (b_save, b_del, b_cancel):
            row.addWidget(b)
        lay.addLayout(row)

    def _done(self, action):
        self.action = action
        self.accept()


class MergeDialog(QDialog):
    def __init__(self, parent, start_dir, initial=()):
        super().__init__(parent)
        self.setWindowTitle("Merge PDF files")
        self.start_dir = start_dir
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Files are joined in this order (top first):"))
        self.list = QListWidget()
        self.list.setMinimumSize(520, 240)
        lay.addWidget(self.list)
        row = QHBoxLayout()
        for text, slot in (("Add files…", self.add_files), ("Remove", self.remove),
                           ("Move up", lambda: self.move(-1)), ("Move down", lambda: self.move(1))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        lay.addLayout(row)
        self.bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.bb.button(QDialogButtonBox.Ok).setText("Merge…")
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        lay.addWidget(self.bb)
        for f in initial:
            self._add(f)
        self._check()

    def _add(self, path):
        it = QListWidgetItem(Path(path).name)
        it.setData(Qt.UserRole, path)
        it.setToolTip(path)
        self.list.addItem(it)

    def _check(self):
        self.bb.button(QDialogButtonBox.Ok).setEnabled(self.list.count() >= 2)

    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Add PDF files", self.start_dir, "PDF files (*.pdf)")
        for f in files:
            self._add(f)
        self._check()

    def remove(self):
        for it in self.list.selectedItems():
            self.list.takeItem(self.list.row(it))
        self._check()

    def move(self, d):
        r = self.list.currentRow()
        n = r + d
        if r < 0 or not 0 <= n < self.list.count():
            return
        it = self.list.takeItem(r)
        self.list.insertItem(n, it)
        self.list.setCurrentRow(n)

    def files(self):
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]


class ConvertThread(QThread):
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, src, dst):
        super().__init__()
        self.src, self.dst = src, dst

    def run(self):
        try:
            from pdf2docx import Converter
            cv = Converter(self.src)
            try:
                cv.convert(self.dst)
            finally:
                cv.close()
            self.done.emit(self.dst)
        except Exception as ex:  # noqa: BLE001
            self.failed.emit(str(ex))


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------
class EmptyState(QWidget):
    """Shown on the viewer until a PDF is opened: the D&A logo and a hint."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        lay.setSpacing(18)
        self.img = QLabel()
        self.img.setAlignment(Qt.AlignCenter)
        self.title = QLabel(APP_NAME)
        self.title.setTextFormat(Qt.PlainText)
        self.title.setAlignment(Qt.AlignCenter)
        self.text = QLabel("Open a PDF  (Ctrl+O)  or drag a file here")
        self.text.setAlignment(Qt.AlignCenter)
        for w in (self.img, self.title, self.text):
            lay.addWidget(w)

    def set_theme(self, t):
        pm = hidpi_pixmap(t["logo"], 190)
        self.img.setPixmap(pm)
        self.img.setVisible(not pm.isNull())
        self.title.setStyleSheet(f"font-size: 22px; font-weight: 600; color: {t['accent']}; background: transparent;")
        self.text.setStyleSheet(f"font-size: 15px; color: {t['muted']}; background: transparent;")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.store = Store()
        self.viewer = Viewer(self.store)
        self.viewer.main = self
        self.viewer.on_page_changed = self._page_changed
        self.viewer.on_modified = self._on_modified
        self.viewer.on_sel_changed = self._on_sel_changed
        self.setCentralWidget(self.viewer)
        self.setAcceptDrops(True)
        self.resize(1280, 800)
        self._busy = False
        self._conv = None
        self._build_ui()
        self._set_theme(self.store.get("night", False))
        self._update_enabled()
        self.setWindowTitle(APP_NAME)

    # ---------- UI construction ----------
    def _act(self, text, slot, shortcut=None, tip=None, checkable=False):
        a = QAction(text, self)
        a.setCheckable(checkable)
        if shortcut:
            a.setShortcut(shortcut)
        a.setToolTip((tip or text) + (f"  ({a.shortcut().toString()})" if shortcut else ""))
        a.triggered.connect(lambda *_: slot())
        self.addAction(a)  # shortcuts keep working while toolbars are hidden
        return a

    def _build_ui(self):
        v = self.viewer
        self.tb = QToolBar("Main")
        self.tb.setMovable(False)
        self.addToolBar(self.tb)
        self.addToolBarBreak()
        self.tb2 = QToolBar("Tools")
        self.tb2.setMovable(False)
        self.addToolBar(self.tb2)

        self.a_open = self._act("Open", self.open_dialog, QKeySequence.Open, "Open a PDF")
        self.a_save = self._act("Save", self.save, QKeySequence.Save, "Save changes to this PDF")
        self.a_saveas = self._act("Save as…", self.save_as, "Ctrl+Shift+S", "Save a copy")
        self.a_undo = self._act("Undo", v.undo_step, QKeySequence.Undo)
        self.a_redo = self._act("Redo", v.redo_step, "Ctrl+Y")
        self.a_prev = self._act("◀", lambda: v.goto_page(v.current_page() - 1), "PgUp", "Previous page")
        self.a_next = self._act("▶", lambda: v.goto_page(v.current_page() + 1), "PgDown", "Next page")
        self.a_zout = self._act("−", lambda: v.set_zoom(v.zoom / 1.15), "Ctrl+-", "Zoom out")
        self.a_zin = self._act("+", lambda: v.set_zoom(v.zoom * 1.15), "Ctrl+=", "Zoom in")
        self.a_fit = self._act("Fit width", v.fit_width, "Ctrl+0", "Fit page to window width")
        self.a_rot = self._act("Rotate", self._rotate, "R", "Rotate view 90°")
        self.a_night = self._act("Night mode", self._toggle_night, "N", "Dark reading mode", True)
        self.a_full = self._act("Fullscreen", self._toggle_full, "F11", "Fullscreen", True)
        self.a_find = self._act("Find", self._focus_search, QKeySequence.Find, "Search text")
        self._act("Next match", lambda: self._hit(1), "F3")
        self._act("Previous match", lambda: self._hit(-1), "Shift+F3")
        self._act("First page", lambda: v.goto_page(0), "Home")
        self._act("Last page", lambda: v.goto_page(10 ** 9), "End")
        self._act("Escape", self._esc, "Esc")

        # annotate / edit tools
        self.a_hl = self._act("Highlight", lambda: self.annotate("highlight"), None,
                              "Highlight the selected text (select text first)")
        self.a_ul = self._act("Underline", lambda: self.annotate("underline"), None,
                              "Underline the selected text")
        self.a_st = self._act("Strike", lambda: self.annotate("strikeout"), None,
                              "Strike through the selected text")
        self.a_hlnote = self._act("Highlight + note…", self.highlight_with_note)
        self.a_note = self._act("Note", lambda: self._start_tool("note"), None,
                                "Add a sticky note: click here, then click on the page", True)
        self.a_text = self._act("Add text", lambda: self._start_tool("text"), None,
                                "Type new text onto the page: click here, then click where it goes", True)
        self.a_edit = self._act("Edit text", self.edit_text, None,
                                "Replace the selected text (select text first)")
        self.a_del = self._act("Delete pages", self.delete_pages, None, "Delete pages from this PDF")
        self.a_merge = self._act("Merge PDFs", self.merge_dialog, None, "Join several PDF files into one")
        self.a_word = self._act("To Word", self.convert_word, None, "Convert this PDF to a Word (.docx) file")

        self.brand_icon = QLabel()
        self.brand_text = QLabel(APP_NAME)
        self.brand_text.setObjectName("brandText")
        self.brand_text.setTextFormat(Qt.PlainText)
        self.tb.addWidget(self.brand_icon)
        self.tb.addWidget(self.brand_text)
        self.tb.addSeparator()
        for a in (self.a_open, self.a_save, self.a_undo, self.a_redo):
            self.tb.addAction(a)
        self.tb.addSeparator()
        self.tb.addAction(self.a_prev)
        self.page_spin = QSpinBox()
        self.page_spin.setMinimum(1)
        self.page_spin.setKeyboardTracking(False)
        self.page_spin.setToolTip("Go to page")
        self.page_spin.valueChanged.connect(self._spin_changed)
        self.tb.addWidget(self.page_spin)
        self.page_total = QLabel(" / 0 ")
        self.tb.addWidget(self.page_total)
        self.tb.addAction(self.a_next)
        self.tb.addSeparator()
        self.tb.addAction(self.a_zout)
        self.zoom_label = QLabel(" 100% ")
        self.zoom_label.setMinimumWidth(50)
        self.zoom_label.setAlignment(Qt.AlignCenter)
        self.tb.addWidget(self.zoom_label)
        self.tb.addAction(self.a_zin)
        self.tb.addAction(self.a_fit)
        self.tb.addSeparator()
        for a in (self.a_rot, self.a_night, self.a_full):
            self.tb.addAction(a)
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search…")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setFixedWidth(150)
        self.search_box.returnPressed.connect(self._search_enter)
        self.search_box.textChanged.connect(self._search_changed)
        self.a_sprev = self._act("▲", lambda: self._hit(-1), None, "Previous match")
        self.a_snext = self._act("▼", lambda: self._hit(1), None, "Next match")
        self.hit_label = QLabel("")
        self.hit_label.setMinimumWidth(48)

        self.tb2.addWidget(QLabel(" Mark up: "))
        for a in (self.a_hl, self.a_ul, self.a_st, self.a_note, self.a_text, self.a_edit):
            self.tb2.addAction(a)
        self.tb2.addSeparator()
        self.tb2.addWidget(QLabel(" File: "))
        for a in (self.a_del, self.a_merge, self.a_word, self.a_saveas):
            self.tb2.addAction(a)
        self.tb2.addSeparator()
        self.tb2.addWidget(self.search_box)
        self.tb2.addAction(self.a_sprev)
        self.tb2.addAction(self.a_snext)
        self.tb2.addWidget(self.hit_label)

        self.hint = EmptyState(self.viewer)
        self.hint.setGeometry(0, 0, self.width(), self.height())
        self.hint.show()
        self.statusBar().showMessage("Ready")

    # ---------- state helpers ----------
    def _update_enabled(self):
        has = self.viewer.doc is not None
        for w in (self.a_prev, self.a_next, self.a_zin, self.a_zout, self.a_fit, self.a_rot,
                  self.a_sprev, self.a_snext, self.page_spin, self.search_box, self.a_note,
                  self.a_text, self.a_del, self.a_word, self.a_saveas):
            w.setEnabled(has)
        self.a_merge.setEnabled(True)
        self.hint.setVisible(not has)
        self._on_modified()
        self._on_sel_changed()

    def _on_sel_changed(self):
        sel = self.viewer.has_selection()
        for a in (self.a_hl, self.a_ul, self.a_st, self.a_edit, self.a_hlnote):
            a.setEnabled(sel)

    def _on_modified(self):
        v = self.viewer
        has = v.doc is not None
        self.a_save.setEnabled(has and v.modified)
        self.a_undo.setEnabled(has and bool(v.undo))
        self.a_redo.setEnabled(has and bool(v.redo))
        if has:
            self.page_spin.setMaximum(len(v.doc))
            self.page_total.setText(f" / {len(v.doc)} ")
            self.setWindowTitle(f"{'* ' if v.modified else ''}{Path(v.path).name} — {APP_NAME}")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.hint.setGeometry(0, 0, self.viewer.width(), self.viewer.height())

    def _page_changed(self, i):
        self._busy = True
        self.page_spin.setValue(i + 1)
        self._busy = False
        self.zoom_label.setText(f" {round(self.viewer.zoom * 100)}% ")

    def _spin_changed(self, v):
        if not self._busy:
            self.viewer.goto_page(v - 1)

    def _warn(self, text):
        QMessageBox.warning(self, APP_NAME, text)

    # ---------- open / save ----------
    def maybe_save(self):
        """True if it is fine to go on (saved, discarded, or nothing to save)."""
        if not (self.viewer.doc and self.viewer.modified):
            return True
        r = QMessageBox.question(self, APP_NAME, "Save changes to this PDF first?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Cancel:
            return False
        if r == QMessageBox.Save:
            return self.save()
        return True

    def open_dialog(self):
        start = self.store.get("last_dir", str(Path.home()))
        path, _ = QFileDialog.getOpenFileName(self, "Open PDF", start, "PDF files (*.pdf);;All files (*)")
        if path:
            self.open_file(path)

    def open_file(self, path):
        if not self.maybe_save():
            return
        try:
            if not self.viewer.load(path):
                return
        except Exception as ex:
            self._warn(f"Could not open this file:\n{ex}")
            return
        self.store.set("last_dir", str(Path(path).parent))
        self.store.set("last_file", os.path.abspath(path))
        self.search_box.clear()
        self._update_enabled()
        self._page_changed(self.viewer.current_page())
        self.viewer.setFocus()

    def save(self):
        v = self.viewer
        if not v.doc:
            return False
        if not v.modified:
            return True
        try:
            v.save()
        except Exception as ex:
            self._warn(f"Could not save:\n{ex}\n\nTry 'Save as…' to save a copy somewhere else.")
            return False
        self.statusBar().showMessage("Saved", 4000)
        return True

    def save_as(self):
        v = self.viewer
        if not v.doc:
            return
        start = str(Path(v.path).with_name(Path(v.path).stem + " (edited).pdf"))
        path, _ = QFileDialog.getSaveFileName(self, "Save a copy", start, "PDF files (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        try:
            v.save(path)
        except Exception as ex:
            self._warn(f"Could not save:\n{ex}")
            return
        self.store.set("last_file", os.path.abspath(path))
        self.statusBar().showMessage(f"Saved to {path}", 5000)

    # ---------- view actions ----------
    def _rotate(self):
        if self.viewer.doc:
            self.viewer.rot = (self.viewer.rot + 90) % 360
            self.viewer.apply_rotation()

    def _toggle_night(self):
        self._set_theme(self.a_night.isChecked())

    def _set_theme(self, on):
        t = DARK if on else LIGHT
        self.a_night.setChecked(on)
        self.store.set("night", on)
        app = QApplication.instance()
        app.setPalette(make_palette(t))
        app.setStyleSheet(make_stylesheet(t))
        self.viewer.set_night(on)
        self.brand_icon.setPixmap(hidpi_pixmap(t["mark"], 24))
        self.hint.set_theme(t)

    def _toggle_full(self):
        if self.a_full.isChecked():
            self.showFullScreen()
            self.tb.hide()
            self.tb2.hide()
            self.statusBar().hide()
        else:
            self.showNormal()
            self.tb.show()
            self.tb2.show()
            self.statusBar().show()

    def _esc(self):
        if self.viewer.tool:
            self._start_tool(None)
        elif self.isFullScreen():
            self.a_full.setChecked(False)
            self._toggle_full()

    def _focus_search(self):
        if self.viewer.doc:
            if self.tb2.isHidden():
                self.tb2.show()
            self.search_box.setFocus()
            self.search_box.selectAll()

    def _search_changed(self, text):
        if not text:
            self.viewer.search("")
            self.hit_label.setText("")

    def _search_enter(self):
        text = self.search_box.text().strip()
        if not text:
            return
        if getattr(self, "_last_query", None) != text or not self.viewer.hits:
            self._last_query = text
            if self.viewer.search(text) == 0:
                self.hit_label.setText(" none ")
                return
        self._hit(1)

    def _hit(self, d):
        if not self.viewer.hits:
            if self.search_box.text().strip():
                self._search_enter()
            return
        self.viewer.step_hit(d)
        self.hit_label.setText(f" {self.viewer.hit_pos + 1}/{len(self.viewer.hits)} ")

    # ---------- mark up ----------
    def annotate(self, kind):
        try:
            self.viewer.annotate_selection(kind)
        except Exception as ex:
            self._warn(f"Could not add the mark:\n{ex}")

    def highlight_with_note(self):
        if not self.viewer.has_selection():
            return
        dlg = TextDialog(self, "Highlight + note", "Note text:")
        if dlg.exec() == QDialog.Accepted:
            text, _ = dlg.result_values()
            try:
                self.viewer.annotate_selection("highlight", text or None)
            except Exception as ex:
                self._warn(f"Could not add the note:\n{ex}")

    def _start_tool(self, tool):
        v = self.viewer
        tool = tool if (tool and v.tool != tool) else None
        v.set_tool(tool)
        self.a_note.setChecked(tool == "note")
        self.a_text.setChecked(tool == "text")
        self.statusBar().showMessage({"note": "Click on the page where the note should go (Esc cancels)",
                                      "text": "Click on the page where the text should go (Esc cancels)"
                                      }.get(tool, "Ready"))

    def tool_click(self, idx, pt):
        tool = self.viewer.tool
        self._start_tool(None)
        if tool == "note":
            self.add_note_at(idx, pt)
        elif tool == "text":
            self.add_text_at(idx, pt)

    def add_note_at(self, idx, pt):
        dlg = TextDialog(self, "Add note", "Note text:")
        if dlg.exec() == QDialog.Accepted:
            text, _ = dlg.result_values()
            if text.strip():
                try:
                    self.viewer.add_note(idx, pt, text)
                except Exception as ex:
                    self._warn(f"Could not add the note:\n{ex}")

    def add_text_at(self, idx, pt):
        dlg = TextDialog(self, "Add text", "Text to add to the page:", with_size=True)
        if dlg.exec() == QDialog.Accepted:
            text, size = dlg.result_values()
            if text.strip():
                try:
                    self.viewer.add_text(idx, pt, text, size)
                except Exception as ex:
                    self._warn(str(ex))

    def edit_text(self):
        v = self.viewer
        if not v.has_selection():
            return
        dlg = TextDialog(self, "Edit text",
                         "Replace the selected text with:\n(the old text is covered and new text is written in its place)",
                         v.selected_text())
        if dlg.exec() == QDialog.Accepted:
            text, _ = dlg.result_values()
            try:
                v.edit_selection(text)
            except Exception as ex:
                self._warn(f"Could not edit the text:\n{ex}")

    def edit_annot(self, idx, xref):
        v = self.viewer
        dlg = AnnotDialog(self, v.annot_content(idx, xref))
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            if dlg.action == AnnotDialog.DELETE:
                v.delete_annot(idx, xref)
            elif dlg.action == AnnotDialog.SAVE:
                v.set_annot_content(idx, xref, dlg.edit.toPlainText())
        except Exception as ex:
            self._warn(f"Could not change the annotation:\n{ex}")

    def context_menu(self, idx, pt, gpos):
        v = self.viewer
        if not v.doc:
            return
        m = QMenu(self)
        if v.has_selection():
            m.addAction("Copy", v.copy_selection)
            for a in (self.a_hl, self.a_ul, self.a_st, self.a_hlnote, self.a_edit):
                m.addAction(a)
            m.addSeparator()
        xref = v.annot_at(idx, pt)
        if xref:
            m.addAction("Open / delete this annotation…", lambda: self.edit_annot(idx, xref))
        m.addAction("Add note here…", lambda: self.add_note_at(idx, pt))
        m.addAction("Add text here…", lambda: self.add_text_at(idx, pt))
        m.exec(gpos)

    # ---------- pages / merge / Word ----------
    def delete_pages(self):
        v = self.viewer
        if not v.doc:
            return
        n = len(v.doc)
        text, ok = QInputDialog.getText(self, "Delete pages",
                                        f"Pages to delete (1-{n}), for example  3  or  2,5-7 :",
                                        text=str(v.current_page() + 1))
        if not ok or not text.strip():
            return
        try:
            pages = parse_pages(text, n)
        except ValueError as ex:
            self._warn(str(ex))
            return
        if not pages:
            return
        if len(pages) >= n:
            self._warn("You can't delete every page.")
            return
        label = ", ".join(str(p + 1) for p in pages)
        if QMessageBox.question(self, APP_NAME, f"Delete page(s) {label}?\n(You can undo with Ctrl+Z.)") != QMessageBox.Yes:
            return
        try:
            v.mutate(lambda doc: doc.delete_pages(pages))
        except Exception as ex:
            self._warn(f"Could not delete the pages:\n{ex}")

    def merge_dialog(self):
        v = self.viewer
        start = self.store.get("last_dir", str(Path.home()))
        initial = [v.path] if (v.doc and not v.modified and v.path and os.path.isfile(v.path)) else []
        dlg = MergeDialog(self, start, initial)
        if dlg.exec() != QDialog.Accepted:
            return
        files = dlg.files()
        out, _ = QFileDialog.getSaveFileName(self, "Save merged PDF", str(Path(start) / "merged.pdf"),
                                             "PDF files (*.pdf)")
        if not out:
            return
        if not out.lower().endswith(".pdf"):
            out += ".pdf"
        try:
            res = pymupdf.open()
            for f in files:
                src = pymupdf.open(f)
                if src.needs_pass:
                    raise ValueError(f"'{Path(f).name}' is password protected. Remove the password first.")
                res.insert_pdf(src)
                src.close()
            res.save(out, garbage=3, deflate=True)
            res.close()
        except Exception as ex:
            self._warn(f"Could not merge:\n{ex}")
            return
        if QMessageBox.question(self, APP_NAME, "Merged file saved.\nOpen it now?") == QMessageBox.Yes:
            self.open_file(out)

    def convert_word(self):
        v = self.viewer
        if not v.doc or self._conv:
            return
        try:
            import pdf2docx  # noqa: F401
        except Exception:
            self._warn("The Word converter (pdf2docx) is not installed in this build.")
            return
        default = str(Path(v.path).with_suffix(".docx"))
        dst, _ = QFileDialog.getSaveFileName(self, "Save as Word document", default, "Word document (*.docx)")
        if not dst:
            return
        if not dst.lower().endswith(".docx"):
            dst += ".docx"
        tmpdir = tempfile.mkdtemp(prefix="spdf_")
        src = os.path.join(tmpdir, "input.pdf")
        Path(src).write_bytes(v.snapshot_bytes())
        self._tmpdir = tmpdir
        self._prog = QProgressDialog("Converting to Word…\nThis can take a minute for long files.", None, 0, 0, self)
        self._prog.setWindowTitle(APP_NAME)
        self._prog.setWindowModality(Qt.WindowModal)
        self._prog.setMinimumDuration(0)
        self._prog.setCancelButton(None)
        self._prog.show()
        self._conv = ConvertThread(src, dst)
        self._conv.done.connect(self._conv_done)
        self._conv.failed.connect(self._conv_failed)
        self._conv.start()

    def _conv_cleanup(self):
        self._prog.close()
        shutil.rmtree(getattr(self, "_tmpdir", ""), ignore_errors=True)
        self._conv.wait()
        self._conv = None

    def _conv_done(self, dst):
        self._conv_cleanup()
        r = QMessageBox.question(self, APP_NAME,
                                 f"Saved:\n{dst}\n\nComplex layouts and Arabic text may need small fixes in Word.\n"
                                 "Open it now?")
        if r == QMessageBox.Yes:
            QDesktopServices.openUrl(QUrl.fromLocalFile(dst))

    def _conv_failed(self, msg):
        self._conv_cleanup()
        self._warn(f"Conversion failed:\n{msg}")

    # ---------- drag & drop / close ----------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if u.isLocalFile() and u.toLocalFile().lower().endswith(".pdf"):
                self.open_file(u.toLocalFile())
                break

    def closeEvent(self, e):
        if not self.maybe_save():
            e.ignore()
            return
        self.viewer.save_state()
        self.store.save()
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("DAPDFReader")
    app.setStyle("Fusion")
    try:  # Windows: own taskbar identity so the D&A icon is used instead of Python's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DA.PDFReader")
    except Exception:
        pass
    icon = QIcon(asset("app.png"))
    if not icon.isNull():
        app.setWindowIcon(icon)
    win = MainWindow()
    win.show()
    args = [a for a in sys.argv[1:] if os.path.isfile(a)]
    target = args[0] if args else win.store.get("last_file")
    if target and os.path.isfile(target):
        QTimer.singleShot(0, lambda: win.open_file(target))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
