"""Side panels: thumbnails, bookmarks, layers, find, changes (history) and markups."""
import csv
import time

import pymupdf
from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

import engineering as eng
from util import APP_NAME


class Panel(QWidget):
    def __init__(self):
        super().__init__()
        self.v = None

    def bind(self, viewer):
        self.v = viewer
        self.refresh()

    def refresh(self):
        pass


# --------------------------------------------------------------------------
class ThumbPanel(Panel):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(QSize(120, 160))
        self.list.setGridSize(QSize(136, 196))
        self.list.setMovement(QListWidget.Static)
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.itemClicked.connect(self._clicked)
        lay.addWidget(self.list)
        self.todo = []
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._batch)
        self._busy = False

    def refresh(self):
        self.timer.stop()
        self.list.blockSignals(True)
        self.list.clear()
        if self.v and self.v.doc:
            blank = QPixmap(120, 160)
            blank.fill(Qt.white)
            for i, (w, h) in enumerate(self.v.page_sizes):
                it = QListWidgetItem(QIcon(blank), str(i + 1))
                it.setTextAlignment(Qt.AlignHCenter)
                it.setData(Qt.UserRole, i)
                self.list.addItem(it)
            self.todo = list(range(len(self.v.page_sizes)))
            self.timer.start(15)
        self.list.blockSignals(False)

    def _batch(self):
        if not self.v or not self.v.doc or not self.todo:
            self.timer.stop()
            return
        for _ in range(2):
            if not self.todo:
                break
            i = self.todo.pop(0)
            if i >= len(self.v.doc) or i >= self.list.count():
                continue
            try:
                pg = self.v.doc[i]
                z = 150 / max(pg.rect.width, pg.rect.height)
                pix = pg.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False)
                img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
                self.list.item(i).setIcon(QIcon(QPixmap.fromImage(img)))
            except Exception:
                pass

    def _clicked(self, it):
        if self.v:
            self.v.goto_page(it.data(Qt.UserRole))

    def set_current(self, i):
        if 0 <= i < self.list.count() and not self.list.item(i).isSelected():
            self.list.blockSignals(True)
            self.list.clearSelection()
            self.list.setCurrentRow(i)
            self.list.scrollToItem(self.list.item(i))
            self.list.blockSignals(False)

    def selected_pages(self):
        return sorted(it.data(Qt.UserRole) for it in self.list.selectedItems())


# --------------------------------------------------------------------------
class BookmarkPanel(Panel):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemClicked.connect(self._clicked)
        lay.addWidget(self.tree)
        self.note = QLabel("This file has no bookmarks.")
        self.note.setAlignment(Qt.AlignCenter)
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        add = QPushButton("Add bookmark here")
        add.clicked.connect(self._add)
        lay.addWidget(add)

    def refresh(self):
        self.tree.clear()
        toc = self.v.doc.get_toc() if self.v and self.v.doc else []
        stack = []
        for lvl, title, page in toc:
            it = QTreeWidgetItem([title])
            it.setData(0, Qt.UserRole, max(0, page - 1))
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            (stack[-1][1].addChild(it) if stack else self.tree.addTopLevelItem(it))
            stack.append((lvl, it))
        self.tree.expandToDepth(0)
        self.note.setVisible(not toc)
        self.tree.setVisible(bool(toc))

    def _clicked(self, it):
        if self.v:
            self.v.goto_page(it.data(0, Qt.UserRole))

    def _add(self):
        if not self.v or not self.v.doc:
            return
        from PySide6.QtWidgets import QInputDialog
        p = self.v.current_page()
        t, ok = QInputDialog.getText(self, APP_NAME, f"Bookmark name (page {p + 1}):", text=f"Page {p + 1}")
        if ok and t.strip():
            self.v.add_bookmark(t.strip(), p)


# --------------------------------------------------------------------------
class LayerPanel(Panel):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.itemChanged.connect(self._changed)
        lay.addWidget(self.list)
        self.note = QLabel("This file has no layers.\n(CAD drawings exported with layers show them here.)")
        self.note.setAlignment(Qt.AlignCenter)
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        row = QHBoxLayout()
        dl = QPushButton("Delete layer…")
        dl.setToolTip("Remove everything drawn on the selected layer, on all pages")
        dl.clicked.connect(self._delete)
        lay.addWidget(dl)
        for text, on in (("Show all", True), ("Hide all", False)):
            b = QPushButton(text)
            b.clicked.connect(lambda *_, o=on: self._all(o))
            row.addWidget(b)
        lay.addLayout(row)

    def refresh(self):
        self.list.blockSignals(True)
        self.list.clear()
        layers = self.v.layers() if self.v and self.v.doc else []
        for l in layers:
            it = QListWidgetItem(l.get("text") or f"Layer {l['number']}")
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if l.get("on") else Qt.Unchecked)
            it.setData(Qt.UserRole, l["number"])
            self.list.addItem(it)
        self.list.blockSignals(False)
        self.note.setVisible(not layers)
        self.list.setVisible(bool(layers))

    def _delete(self):
        it = self.list.currentItem()
        if not it or not self.v:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(self, APP_NAME, "Click a layer in the list first.")
            return
        num = it.data(Qt.UserRole)
        conf = next((l for l in self.v.layers() if l["number"] == num), None)
        ocg = self._ocg_xref(conf)
        if not ocg:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(self, APP_NAME, "This layer cannot be deleted (it is a group heading).")
            return
        self.window().delete_layer(ocg, it.text(), self.v)

    def _ocg_xref(self, conf):
        if not conf:
            return 0
        if conf.get("xref"):
            return conf["xref"]
        try:
            for x, v in self.v.doc.get_ocgs().items():
                if v.get("name") == conf.get("text"):
                    return x
        except Exception:
            pass
        return 0

    def _changed(self, it):
        self.v.set_layer(it.data(Qt.UserRole), it.checkState() == Qt.Checked)

    def _all(self, on):
        self.list.blockSignals(True)
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setCheckState(Qt.Checked if on else Qt.Unchecked)
            self.v.doc.set_layer_ui_config(it.data(Qt.UserRole), 0 if on else 2)
        self.list.blockSignals(False)
        self.v.invalidate()


# --------------------------------------------------------------------------
class SearchPanel(Panel):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        row = QHBoxLayout()
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Find a word or text in this file…")
        self.edit.setClearButtonEnabled(True)
        self.edit.returnPressed.connect(self.go)
        go = QPushButton("Find")
        go.setObjectName("primary")
        go.clicked.connect(self.go)
        row.addWidget(self.edit)
        row.addWidget(go)
        lay.addLayout(row)
        opts = QHBoxLayout()
        self.case = QCheckBox("Match case")
        self.whole = QCheckBox("Whole word")
        opts.addWidget(self.case)
        opts.addWidget(self.whole)
        opts.addStretch()
        lay.addLayout(opts)
        nav = QHBoxLayout()
        self.prev, self.next = QPushButton("◀ Previous"), QPushButton("Next ▶")
        self.prev.clicked.connect(lambda: self.step(-1))
        self.next.clicked.connect(lambda: self.step(1))
        self.count = QLabel("")
        nav.addWidget(self.prev)
        nav.addWidget(self.next)
        nav.addWidget(self.count, 1)
        lay.addLayout(nav)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._row)
        lay.addWidget(self.list)
        self.results = []

    def focus(self):
        self.edit.setFocus()
        self.edit.selectAll()

    def refresh(self):
        self.list.clear()
        self.results = []
        self.count.setText("")

    def go(self):
        if not self.v or not self.v.doc:
            return
        text = self.edit.text().strip()
        self.results = self.v.search_all(text, self.case.isChecked(), self.whole.isChecked())
        self.list.blockSignals(True)
        self.list.clear()
        for r in self.results:
            self.list.addItem(f"p.{r['page'] + 1}   {r['snippet']}")
        self.list.blockSignals(False)
        n = len(self.results)
        self.count.setText(f"{n} result{'s' if n != 1 else ''}" if text else "")
        if n:
            self.list.setCurrentRow(0)
        elif text:
            self.count.setText("Not found")

    def _row(self, row):
        if row >= 0 and self.v:
            self.v.show_hit(row)

    def step(self, d):
        if not self.results:
            self.go()
            return
        pos = self.v.step_hit(d)
        if pos >= 0:
            self.list.blockSignals(True)
            self.list.setCurrentRow(pos)
            self.list.blockSignals(False)
            self.count.setText(f"{pos + 1} of {len(self.results)}")


# --------------------------------------------------------------------------
class HistoryPanel(Panel):
    """List of changes made in this session. Click one to go back to (or forward to) that state."""

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addWidget(QLabel("Click a step to return to that state. A new change after going back replaces the later steps."))
        lay.itemAt(0).widget().setWordWrap(True)
        self.list = QListWidget()
        self.list.itemClicked.connect(self._clicked)
        lay.addWidget(self.list)
        row = QHBoxLayout()
        self.undo, self.redo = QPushButton("Undo"), QPushButton("Redo")
        self.undo.clicked.connect(lambda: self.v and self.v.undo_step())
        self.redo.clicked.connect(lambda: self.v and self.v.redo_step())
        row.addWidget(self.undo)
        row.addWidget(self.redo)
        lay.addLayout(row)

    def refresh(self):
        self.list.clear()
        v = self.v
        if not v or not v.doc:
            return
        first = QListWidgetItem("● Opened file" if not v.hist_off else "● Earliest kept state")
        first.setData(Qt.UserRole, v.hist_off)
        self.list.addItem(first)
        for k, h in enumerate(v.hist[v.hist_off:], v.hist_off + 1):
            it = QListWidgetItem(f"{time.strftime('%H:%M:%S', time.localtime(h['time']))}   {h['label']}")
            it.setData(Qt.UserRole, k)
            self.list.addItem(it)
        for i in range(self.list.count()):
            it = self.list.item(i)
            f = it.font()
            k = it.data(Qt.UserRole)
            f.setBold(k == v.pos)
            f.setItalic(k > v.pos)
            it.setFont(f)
            if k > v.pos:
                it.setForeground(self.palette().mid())
        self.list.setCurrentRow(v.pos - v.hist_off)
        self.undo.setEnabled(v.can_undo())
        self.redo.setEnabled(v.can_redo())

    def _clicked(self, it):
        if self.v:
            self.v.goto_history(it.data(Qt.UserRole))


# --------------------------------------------------------------------------
class MarkupsPanel(Panel):
    """Every annotation and measurement in the file, with totals and CSV export."""

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter markups…")
        self.filter.textChanged.connect(self.refresh)
        lay.addWidget(self.filter)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Page", "Type", "Content"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSortingEnabled(True)
        self.tree.itemDoubleClicked.connect(self._open)
        self.tree.setColumnWidth(0, 48)
        self.tree.setColumnWidth(1, 100)
        lay.addWidget(self.tree)
        self.total = QLabel("")
        self.total.setWordWrap(True)
        lay.addWidget(self.total)
        row = QHBoxLayout()
        d = QPushButton("Delete")
        d.clicked.connect(self._delete)
        c = QPushButton("Export CSV…")
        c.clicked.connect(self.export_csv)
        x = QPushButton("Excel…")
        x.setToolTip("Measurements, counts and comments as an Excel workbook")
        x.clicked.connect(lambda: self.window().export_takeoff())
        row.addWidget(d)
        row.addWidget(c)
        row.addWidget(x)
        lay.addLayout(row)
        self.items = []

    def refresh(self):
        self.tree.clear()
        self.items = self.v.list_markups() if self.v and self.v.doc else []
        q = self.filter.text().lower().strip()
        tl = ta = 0.0
        unit = self.v.unit if self.v else "m"
        for m in self.items:
            text = m["content"].replace("\r", " ").replace("\n", " ")
            if q and q not in (m["type"] + " " + text).lower():
                continue
            it = _NumItem([str(m["page"] + 1), m["type"], text])
            it.setData(0, Qt.UserRole, m)
            self.tree.addTopLevelItem(it)
            if m["meas"]:
                if m["meas"]["kind"] == "len":
                    tl += m["meas"]["value"]
                else:
                    ta += m["meas"]["value"]
        parts = []
        counts = {}
        for m in self.items:
            if m.get("count"):
                counts[m["count"]] = counts.get(m["count"], 0) + 1
        if counts:
            parts.append("Counts: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        if tl:
            parts.append("Total length: " + eng.fmt_len(tl, unit))
        if ta:
            parts.append("Total area: " + eng.fmt_area(ta, unit))
        self.total.setText("   ".join(parts))
        self.tree.sortByColumn(0, Qt.AscendingOrder)

    def _open(self, it, *_):
        m = it.data(0, Qt.UserRole)
        if self.v:
            self.v.goto_rect(m["page"], m["rect"])

    def _delete(self):
        it = self.tree.currentItem()
        if it and self.v:
            m = it.data(0, Qt.UserRole)
            self.v.delete_annot(m["page"], m["xref"])

    def export_csv(self):
        if not self.v or not self.items:
            QMessageBox.information(self, APP_NAME, "There are no markups to export.")
            return
        base = (self.v.path or "markups").rsplit(".", 1)[0] + "_markups.csv"
        f, _ = QFileDialog.getSaveFileName(self, "Export markups", base, "CSV (*.csv)")
        if not f:
            return
        unit = self.v.unit
        with open(f, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["Page", "Type", "Value (" + unit + ")", "Unit", "Content"])
            for m in sorted(self.items, key=lambda m: m["page"]):
                val = ""
                if m["meas"]:
                    mm = m["meas"]["value"]
                    val = round(mm / (eng.UNITS[unit] ** (1 if m["meas"]["kind"] == "len" else 2)), 4)
                w.writerow([m["page"] + 1, m["type"], val,
                            unit + ("²" if m["meas"] and m["meas"]["kind"] == "area" else ""), m["content"]])
        self.total.setText(f"Saved {f}")


class _NumItem(QTreeWidgetItem):
    def __lt__(self, other):
        col = self.treeWidget().sortColumn()
        if col == 0:
            return int(self.text(0)) < int(other.text(0))
        return self.text(col).lower() < other.text(col).lower()
