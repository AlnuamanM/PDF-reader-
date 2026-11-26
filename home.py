"""Home page: open files, recent files with previews, and PDF search (by name and inside the files)."""
import os
import time
from pathlib import Path

import pymupdf
from PySide6.QtCore import QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QPushButton, QStackedWidget, QVBoxLayout,
                               QWidget)

from brand import hidpi_pixmap
from util import human_size, thumb_path

SKIP_DIRS = {"windows", "program files", "program files (x86)", "appdata", "node_modules", "$recycle.bin",
             "system volume information", ".git"}


class SearchThread(QThread):
    found = Signal(str, str)       # path, note
    progress = Signal(str)
    finished_ok = Signal(int)

    def __init__(self, folders, query, inside):
        super().__init__()
        self.folders, self.query, self.inside = folders, query.strip(), inside
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        tokens = self.query.lower().split()
        n = scanned = 0
        for folder in self.folders:
            for root, dirs, files in os.walk(folder):
                if self._stop:
                    return
                dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in SKIP_DIRS]
                for f in files:
                    if self._stop:
                        return
                    if not f.lower().endswith(".pdf"):
                        continue
                    path = os.path.join(root, f)
                    scanned += 1
                    if scanned % 25 == 0:
                        self.progress.emit(f"Searching… {scanned} PDF files checked, {n} found")
                    name = f.lower()
                    if all(t in name for t in tokens):
                        n += 1
                        self.found.emit(path, "name")
                    elif self.inside and self._in_file(path):
                        n += 1
                        self.found.emit(path, "content")
        self.progress.emit(f"Done. {scanned} PDF files checked, {n} found.")
        self.finished_ok.emit(n)

    def _in_file(self, path):
        try:
            if os.path.getsize(path) > 120 * 1024 * 1024:
                return False
            with pymupdf.open(path) as d:
                if d.needs_pass:
                    return False
                for pg in d:
                    if self._stop:
                        return False
                    if pg.search_for(self.query, quads=False):
                        return True
        except Exception:
            return False
        return False


class FileList(QListWidget):
    """Icon grid of files: thumbnail, name."""
    openRequested = Signal(str)

    def __init__(self):
        super().__init__()
        self.setViewMode(QListWidget.IconMode)
        self.setIconSize(QSize(120, 160))
        self.setGridSize(QSize(170, 232))
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setWordWrap(True)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.itemActivated.connect(lambda it: self.openRequested.emit(it.data(Qt.UserRole)))
        self.itemClicked.connect(lambda it: self.openRequested.emit(it.data(Qt.UserRole)))
        self.queue = []
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._thumb)

    def add(self, path, note=""):
        info = ""
        try:
            st = os.stat(path)
            info = f"{human_size(st.st_size)} · {time.strftime('%d %b %Y', time.localtime(st.st_mtime))}"
        except OSError:
            pass
        blank = QPixmap(120, 160)
        blank.fill(Qt.white)
        it = QListWidgetItem(QIcon(blank), f"{Path(path).name}\n{info}" + (f"\n{note}" if note else ""))
        it.setData(Qt.UserRole, path)
        it.setToolTip(path)
        it.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.addItem(it)
        self.queue.append(it)
        if not self.timer.isActive():
            self.timer.start(20)

    def clear_all(self):
        self.queue = []
        self.clear()

    def _thumb(self):
        if not self.queue:
            self.timer.stop()
            return
        it = self.queue.pop(0)
        try:
            path = it.data(Qt.UserRole)
        except RuntimeError:
            return
        tp = thumb_path(path)
        pm = QPixmap(str(tp)) if tp.exists() else QPixmap()
        if pm.isNull():
            try:
                with pymupdf.open(path) as d:
                    if d.needs_pass or len(d) == 0:
                        return
                    pg = d[0]
                    z = 300 / max(pg.rect.width, pg.rect.height)
                    pix = pg.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False)
                    img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
                    pm = QPixmap.fromImage(img)
                    pm.save(str(tp), "PNG")
            except Exception:
                return
        it.setIcon(QIcon(pm.scaled(240, 320, Qt.KeepAspectRatio, Qt.SmoothTransformation)))


class HomePage(QWidget):
    openRequested = Signal(str)
    openDialogRequested = Signal()

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.thread = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(36, 24, 36, 16)
        lay.setSpacing(12)

        head = QHBoxLayout()
        self.logo = QLabel()
        head.addWidget(self.logo)
        head.addStretch()
        op = QPushButton("  Open PDF…  ")
        op.setObjectName("primary")
        op.setMinimumHeight(36)
        op.clicked.connect(self.openDialogRequested)
        head.addWidget(op)
        lay.addLayout(head)

        # search row
        row = QHBoxLayout()
        self.q = QLineEdit()
        self.q.setPlaceholderText("Search PDF files on this computer by name…")
        self.q.setClearButtonEnabled(True)
        self.q.setMinimumHeight(34)
        self.q.returnPressed.connect(self.start_search)
        go = QPushButton("Search")
        go.setMinimumHeight(34)
        go.clicked.connect(self.start_search)
        fol = QPushButton("Folders…")
        fol.setMinimumHeight(34)
        fol.clicked.connect(self.choose_folders)
        row.addWidget(self.q, 1)
        row.addWidget(go)
        row.addWidget(fol)
        lay.addLayout(row)
        row2 = QHBoxLayout()
        self.inside = QCheckBox("Also search inside the files (slower)")
        self.where = QLabel("")
        self.where.setObjectName("hint")
        row2.addWidget(self.inside)
        row2.addStretch()
        row2.addWidget(self.where)
        lay.addLayout(row2)

        self.title = QLabel("Recent files")
        self.title.setStyleSheet("font-size:16px; font-weight:600;")
        lay.addWidget(self.title)
        self.stack = QStackedWidget()
        self.recent = FileList()
        self.recent.openRequested.connect(self.openRequested)
        self.recent.setContextMenuPolicy(Qt.CustomContextMenu)
        self.recent.customContextMenuRequested.connect(self._menu)
        self.results = FileList()
        self.results.openRequested.connect(self.openRequested)
        self.stack.addWidget(self.recent)
        self.stack.addWidget(self.results)
        lay.addWidget(self.stack, 1)
        self.status = QLabel("")
        lay.addWidget(self.status)
        self.empty = QLabel("No recent files yet.\nOpen a PDF, drag one onto the window, or search above.")
        self.empty.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.empty)
        from util import CREDITS
        credit = QLabel(f"{CREDITS['product']} {CREDITS['version']} · {CREDITS['name_en']} · {CREDITS['name_ar']} · "
                        f"{CREDITS['phone']} · {CREDITS['copyright']}")
        credit.setObjectName("hint")
        credit.setAlignment(Qt.AlignCenter)
        credit.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(credit)
        self.set_theme("logo.png")
        self.refresh_recent()
        self._folders_text()

    def set_theme(self, logo):
        self.logo.setPixmap(hidpi_pixmap(logo, 44))

    def refresh_recent(self):
        self.stop_search()
        self.recent.clear_all()
        for r in self.store.recent():
            self.recent.add(r["path"])
        has = self.recent.count() > 0
        self.empty.setVisible(not has)
        self.stack.setCurrentWidget(self.recent)
        self.title.setText("Recent files")
        self.status.setText("")

    def _folders_text(self):
        fs = self.store.search_folders()
        self.where.setText("Searching in: " + ", ".join(Path(f).name or f for f in fs) if fs else "No folders chosen")

    def choose_folders(self):
        cur = list(self.store.search_folders())
        m = QMenu(self)
        add = m.addAction("Add a folder…")
        m.addSeparator()
        rm = {m.addAction("Remove: " + f): f for f in cur}
        act = m.exec(self.cursor().pos())
        if act == add:
            f = QFileDialog.getExistingDirectory(self, "Add a folder to search", cur[0] if cur else str(Path.home()))
            if f and f not in cur:
                cur.append(f)
        elif act in rm:
            cur.remove(rm[act])
        else:
            return
        self.store.set("search_folders", cur)
        self._folders_text()

    def start_search(self):
        text = self.q.text().strip()
        if not text:
            self.refresh_recent()
            return
        self.stop_search()
        self.results.clear_all()
        self.stack.setCurrentWidget(self.results)
        self.empty.hide()
        self.title.setText(f"Results for “{text}”")
        folders = self.store.search_folders()
        if not folders:
            self.status.setText("Choose a folder to search first.")
            return
        self.thread = SearchThread(folders, text, self.inside.isChecked())
        self.thread.found.connect(lambda p, n: self.results.add(p, "found in file text" if n == "content" else ""))
        self.thread.progress.connect(self.status.setText)
        self.thread.start()

    def stop_search(self):
        if self.thread and self.thread.isRunning():
            self.thread.stop()
            self.thread.wait(1500)
        self.thread = None

    def _menu(self, pos):
        it = self.recent.itemAt(pos)
        if not it:
            return
        m = QMenu(self)
        a_open = m.addAction("Open")
        a_folder = m.addAction("Show in folder")
        a_rm = m.addAction("Remove from list")
        act = m.exec(self.recent.mapToGlobal(pos))
        path = it.data(Qt.UserRole)
        if act == a_open:
            self.openRequested.emit(path)
        elif act == a_folder:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))
        elif act == a_rm:
            self.store.remove_recent(path)
            self.refresh_recent()
