"""Simple PDF Reader - a small, fast PDF viewer for Windows (PySide6 + PyMuPDF)."""
import json
import os
import sys
from collections import OrderedDict
from pathlib import Path

import pymupdf
from PySide6.QtCore import QEvent, QPointF, QRectF, QStandardPaths, Qt, QTimer
from PySide6.QtGui import (QAction, QColor, QImage, QKeySequence, QPainter,
                           QPalette, QPixmap)
from PySide6.QtWidgets import (QApplication, QFileDialog, QInputDialog, QLabel,
                               QLineEdit, QMainWindow, QMessageBox, QScrollArea,
                               QSpinBox, QToolBar, QWidget)

APP_NAME = "Simple PDF Reader"
PAGE_GAP = 12
MIN_ZOOM, MAX_ZOOM = 0.2, 6.0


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
        while len(files) > 300:  # keep the file small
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
        self.setCursor(Qt.IBeamCursor)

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
                       QColor(51, 144, 255, 90))

    def _pt(self, e):
        z = self.viewer.zoom
        return QPointF(e.position().x() / z, e.position().y() / z)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.viewer.sel_begin(self.index, self._pt(e))

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self.viewer.sel_extend(self.index, self._pt(e))


class Viewer(QScrollArea):
    def __init__(self, store):
        super().__init__()
        self.store = store
        self.doc = None
        self.path = None
        self.zoom = 1.0
        self.rot = 0
        self.night = False
        self.base_rot = []
        self.pages = []
        self.page_sizes = []
        self.cache = OrderedDict()
        self.words_cache = {}
        self.hits = []          # [(page_index, Rect)]
        self.hit_pos = -1
        self.sel = None         # (page, anchor_word, current_word)
        self.on_page_changed = None
        self.container = QWidget()
        self.setWidget(self.container)
        self.setWidgetResizable(False)
        self.setAlignment(Qt.AlignHCenter)
        self.verticalScrollBar().valueChanged.connect(self._scrolled)
        self.setFocusPolicy(Qt.StrongFocus)
        self.set_night(False)

    # ---------- document ----------
    def load(self, path, password=None):
        doc = pymupdf.open(path)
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
        return True

    def close_doc(self):
        self.save_state()
        for w in self.pages:
            w.deleteLater()
        self.pages, self.cache, self.words_cache = [], OrderedDict(), {}
        self.hits, self.hit_pos, self.sel = [], -1, None
        if self.doc:
            self.doc.close()
        self.doc = None

    def save_state(self):
        if self.doc and self.path:
            self.store.set_file_state(self.path, {"page": self.current_page(), "zoom": self.zoom,
                                                  "rot": self.rot})

    def _build_pages(self):
        self.pages = []
        for i in range(len(self.doc)):
            w = PageWidget(self, i)
            w.show()
            self.pages.append(w)

    def apply_rotation(self, initial=False):
        page = self.current_page() if not initial else 0
        for i, pg in enumerate(self.doc):
            pg.set_rotation((self.base_rot[i] + self.rot) % 360)
        self.page_sizes = [(pg.rect.width, pg.rect.height) for pg in self.doc]
        self.cache.clear()
        self.words_cache.clear()
        self.sel = None
        self.hits, self.hit_pos = [], -1
        if not initial:
            self.relayout()
            self.goto_page(page)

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
        if self.doc:
            page, frac = self._anchor()
            self.relayout()
            self._restore_anchor(page, frac)

    def _anchor(self):
        i = self.current_page()
        w = self.pages[i]
        frac = (self.verticalScrollBar().value() - w.y()) / max(1, w.height())
        return i, frac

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
        if self.on_page_changed and self.doc:
            self.on_page_changed(self.current_page())

    # ---------- zoom ----------
    def set_zoom(self, z):
        if not self.doc:
            return
        z = max(MIN_ZOOM, min(MAX_ZOOM, z))
        if abs(z - self.zoom) < 1e-3:
            return
        page, frac = self._anchor()
        self.zoom = z
        self.relayout()
        self._restore_anchor(page, frac)
        if self.on_page_changed:
            self.on_page_changed(self.current_page())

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
        bg = "#2b2b2b" if on else "#d9d9d9"
        self.setStyleSheet(f"QScrollArea {{ background: {bg}; border: none; }}")
        self.container.setStyleSheet(f"background: {bg};")
        self.container.update()
        for w in self.pages:
            w.update()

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

    def sel_begin(self, idx, pt):
        self.setFocus()
        old = self.sel
        n = self._nearest(idx, pt)
        self.sel = None if n is None else (idx, n, n)
        if old:
            self.pages[old[0]].update()
        if self.sel:
            self.pages[idx].update()

    def sel_extend(self, idx, pt):
        if self.sel and self.sel[0] == idx:
            n = self._nearest(idx, pt)
            if n is not None:
                self.sel = (idx, self.sel[1], n)
                self.pages[idx].update()

    def selected_words(self, idx):
        if not self.sel or self.sel[0] != idx:
            return []
        lo, hi = sorted(self.sel[1:])
        return self.words(idx)[lo:hi + 1]

    def selected_text(self):
        if not self.sel:
            return ""
        ws = self.selected_words(self.sel[0])
        lines, last = [], None
        for w in ws:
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
        self.container.update()
        for w in self.pages:
            w.update()
        return len(self.hits)

    def hits_on(self, idx):
        return [(r, n == self.hit_pos) for n, (i, r) in enumerate(self.hits) if i == idx]

    def step_hit(self, direction):
        if not self.hits:
            return
        if self.hit_pos < 0:
            # first hit at/after the current page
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
# Main window
# --------------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.store = Store()
        self.viewer = Viewer(self.store)
        self.viewer.on_page_changed = self._page_changed
        self.setCentralWidget(self.viewer)
        self.setAcceptDrops(True)
        self.resize(1100, 800)
        self._busy = False
        self._build_ui()
        self._set_theme(self.store.get("night", False))
        self._update_enabled()
        self.setWindowTitle(APP_NAME)

    def _act(self, text, slot, shortcut=None, tip=None, checkable=False):
        a = QAction(text, self)
        a.setCheckable(checkable)
        if shortcut:
            a.setShortcut(shortcut)
        a.setToolTip((tip or text) + (f"  ({a.shortcut().toString()})" if shortcut else ""))
        a.triggered.connect(slot)
        self.addAction(a)  # keeps shortcuts alive when the toolbar is hidden
        return a

    def _build_ui(self):
        self.tb = QToolBar("Main")
        self.tb.setMovable(False)
        self.addToolBar(self.tb)

        self.a_open = self._act("Open", self.open_dialog, QKeySequence.Open, "Open a PDF")
        self.a_prev = self._act("◀", lambda: self.viewer.goto_page(self.viewer.current_page() - 1),
                                "PgUp", "Previous page")
        self.a_next = self._act("▶", lambda: self.viewer.goto_page(self.viewer.current_page() + 1),
                                "PgDown", "Next page")
        self.a_zout = self._act("−", lambda: self.viewer.set_zoom(self.viewer.zoom / 1.15),
                                "Ctrl+-", "Zoom out")
        self.a_zin = self._act("+", lambda: self.viewer.set_zoom(self.viewer.zoom * 1.15),
                               "Ctrl+=", "Zoom in")
        self.a_fit = self._act("Fit width", self.viewer.fit_width, "Ctrl+0", "Fit page to window width")
        self.a_rot = self._act("Rotate", self._rotate, "R", "Rotate pages 90°")
        self.a_night = self._act("Night mode", self._toggle_night, "N", "Dark reading mode", True)
        self.a_full = self._act("Fullscreen", self._toggle_full, "F11", "Fullscreen", True)
        self.a_find = self._act("Find", self._focus_search, QKeySequence.Find, "Search text")
        self.a_next_hit = self._act("Next match", lambda: self._hit(1), "F3")
        self.a_prev_hit = self._act("Previous match", lambda: self._hit(-1), "Shift+F3")
        self.a_home = self._act("First page", lambda: self.viewer.goto_page(0), "Home")
        self.a_end = self._act("Last page", lambda: self.viewer.goto_page(10**9), "End")
        self.a_esc = self._act("Exit fullscreen", self._esc, "Esc")

        self.tb.addAction(self.a_open)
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
        self.tb.addAction(self.a_rot)
        self.tb.addAction(self.a_night)
        self.tb.addAction(self.a_full)
        self.tb.addSeparator()

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search…")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setMaximumWidth(220)
        self.search_box.returnPressed.connect(self._search_enter)
        self.search_box.textChanged.connect(self._search_changed)
        self.tb.addWidget(self.search_box)
        self.a_sprev = self._act("▲", lambda: self._hit(-1), None, "Previous match")
        self.a_snext = self._act("▼", lambda: self._hit(1), None, "Next match")
        self.tb.addAction(self.a_sprev)
        self.tb.addAction(self.a_snext)
        self.hit_label = QLabel("")
        self.hit_label.setMinimumWidth(70)
        self.tb.addWidget(self.hit_label)

        self.hint = QLabel("Open a PDF  (Ctrl+O)  or drag a file here", self.viewer)
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setStyleSheet("font-size: 18px; color: gray; background: transparent;")
        self.hint.setGeometry(0, 0, self.width(), self.height())
        self.hint.show()

    # ---------- helpers ----------
    def _update_enabled(self):
        has = self.viewer.doc is not None
        for w in (self.a_prev, self.a_next, self.a_zin, self.a_zout, self.a_fit, self.a_rot,
                  self.a_sprev, self.a_snext, self.page_spin, self.search_box):
            w.setEnabled(has)
        self.hint.setVisible(not has)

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

    # ---------- actions ----------
    def open_dialog(self):
        start = self.store.get("last_dir", str(Path.home()))
        path, _ = QFileDialog.getOpenFileName(self, "Open PDF", start, "PDF files (*.pdf);;All files (*)")
        if path:
            self.open_file(path)

    def open_file(self, path):
        try:
            if not self.viewer.load(path):
                return
        except Exception as ex:
            QMessageBox.warning(self, APP_NAME, f"Could not open this file:\n{ex}")
            return
        self.store.set("last_dir", str(Path(path).parent))
        self.store.set("last_file", os.path.abspath(path))
        self.page_spin.setMaximum(len(self.viewer.doc))
        self.page_total.setText(f" / {len(self.viewer.doc)} ")
        self.search_box.clear()
        self.setWindowTitle(f"{Path(path).name} — {APP_NAME}")
        self._update_enabled()
        self._page_changed(self.viewer.current_page())
        self.viewer.setFocus()

    def _rotate(self):
        if self.viewer.doc:
            self.viewer.rot = (self.viewer.rot + 90) % 360
            self.viewer.apply_rotation()

    def _toggle_night(self):
        self._set_theme(self.a_night.isChecked())

    def _set_theme(self, on):
        self.a_night.setChecked(on)
        self.store.set("night", on)
        app = QApplication.instance()
        pal = QPalette()
        if on:
            pal.setColor(QPalette.Window, QColor(45, 45, 45))
            pal.setColor(QPalette.WindowText, Qt.white)
            pal.setColor(QPalette.Base, QColor(30, 30, 30))
            pal.setColor(QPalette.Text, Qt.white)
            pal.setColor(QPalette.Button, QColor(60, 60, 60))
            pal.setColor(QPalette.ButtonText, Qt.white)
            pal.setColor(QPalette.ToolTipBase, QColor(60, 60, 60))
            pal.setColor(QPalette.ToolTipText, Qt.white)
            pal.setColor(QPalette.Highlight, QColor(51, 120, 220))
            pal.setColor(QPalette.PlaceholderText, QColor(150, 150, 150))
            pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(120, 120, 120))
            pal.setColor(QPalette.Disabled, QPalette.WindowText, QColor(120, 120, 120))
        else:
            pal = app.style().standardPalette()
        app.setPalette(pal)
        self.viewer.set_night(on)

    def _toggle_full(self):
        if self.a_full.isChecked():
            self.showFullScreen()
            self.tb.hide()
        else:
            self.showNormal()
            self.tb.show()

    def _esc(self):
        if self.isFullScreen():
            self.a_full.setChecked(False)
            self._toggle_full()

    def _focus_search(self):
        if self.viewer.doc:
            if self.tb.isHidden():
                self.tb.show()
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
            n = self.viewer.search(text)
            if n == 0:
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
        self.viewer.save_state()
        self.store.save()
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("SimplePDFReader")
    app.setStyle("Fusion")
    win = MainWindow()
    win.show()
    args = [a for a in sys.argv[1:] if os.path.isfile(a)]
    target = args[0] if args else win.store.get("last_file")
    if target and os.path.isfile(target):
        QTimer.singleShot(0, lambda: win.open_file(target))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
