"""Dialogs: text, split, merge, print, export, signatures & stamps, scale, properties."""
import datetime
import math
import os
from pathlib import Path

import pymupdf
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRect, QRectF, QSize, Qt, QThread, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap,
                           QTransform)
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox,
                               QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QProgressDialog, QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget)

import engineering as eng
from util import APP_NAME, human_size, is_rtl, page_size_name, parse_pages, sub_dir


def _buttons(dlg, ok="OK"):
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.button(QDialogButtonBox.Ok).setText(ok)
    bb.button(QDialogButtonBox.Ok).setObjectName("primary")
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    return bb


def color_button(initial, parent=None):
    """A small button showing a colour; clicking opens the colour picker. .color() -> (r,g,b) 0..1"""
    class CB(QPushButton):
        changed = Signal()

        def __init__(s, c):
            super().__init__()
            s.c = QColor(c)
            s.setFixedWidth(46)
            s.clicked.connect(s.pick)
            s.paint()

        def paint(s):
            s.setStyleSheet(f"background:{s.c.name()}; border:1px solid #888; border-radius:4px;")

        def pick(s):
            c = QColorDialog.getColor(s.c, s, "Colour")
            if c.isValid():
                s.c = c
                s.paint()
                s.changed.emit()

        def color(s):
            return (s.c.redF(), s.c.greenF(), s.c.blueF())
    return CB(initial)


# --------------------------------------------------------------------------
# text / note
# --------------------------------------------------------------------------
class TextDialog(QDialog):
    def __init__(self, parent, title="Text", text="", note=False, size=12, color=(0, 0, 0)):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        self.edit = QPlainTextEdit(text)
        self.edit.setMinimumHeight(110)
        lay.addWidget(self.edit)
        self.size = QSpinBox()
        self.size.setRange(4, 200)
        self.size.setValue(int(round(size)))
        self.bold, self.italic = QCheckBox("Bold"), QCheckBox("Italic")
        self.col = color_button(QColor.fromRgbF(*color))
        if not note:
            row = QHBoxLayout()
            row.addWidget(QLabel("Size"))
            row.addWidget(self.size)
            row.addWidget(self.bold)
            row.addWidget(self.italic)
            row.addWidget(self.col)
            row.addStretch()
            lay.addLayout(row)
        lay.addWidget(_buttons(self))
        self.edit.setFocus()

    def values(self):
        return dict(text=self.edit.toPlainText().strip(), size=self.size.value(), bold=self.bold.isChecked(),
                    italic=self.italic.isChecked(), color=self.col.color())


# --------------------------------------------------------------------------
# split / merge / extract
# --------------------------------------------------------------------------
class SplitDialog(QDialog):
    """Split the document into several files."""

    def __init__(self, parent, data, name, toc):
        super().__init__(parent)
        self.setWindowTitle("Split PDF")
        self.setMinimumWidth(480)
        self.data, self.name, self.toc = data, name, toc
        with pymupdf.open(stream=data, filetype="pdf") as d:
            self.n = len(d)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"{self.n} pages. Choose how to split:"))
        self.g = QButtonGroup(self)
        self.rb = {}
        for key, text in (("ranges", "By page ranges – each range becomes a file"),
                          ("every", "Every N pages"),
                          ("each", "Each page as a separate file"),
                          ("bookmarks", "By top-level bookmarks")):
            rb = QRadioButton(text)
            self.g.addButton(rb)
            self.rb[key] = rb
            lay.addWidget(rb)
        self.rb["ranges"].setChecked(True)
        self.rb["bookmarks"].setEnabled(any(t[0] == 1 for t in toc))
        form = QFormLayout()
        self.ranges = QLineEdit("1-" + str(max(1, self.n // 2)) + ", " + str(min(self.n, self.n // 2 + 1)) + "-" + str(self.n))
        self.ranges.setToolTip("Separate files with commas, e.g.  1-3, 4-6, 7")
        self.every = QSpinBox()
        self.every.setRange(1, max(1, self.n))
        self.every.setValue(1 if self.n < 2 else min(5, self.n))
        form.addRow("Ranges", self.ranges)
        form.addRow("N =", self.every)
        self.folder = QLineEdit(str(Path(name).parent) if name else str(Path.home()))
        b = QPushButton("Browse…")
        b.clicked.connect(self._browse)
        h = QHBoxLayout()
        h.addWidget(self.folder)
        h.addWidget(b)
        form.addRow("Save in", h)
        lay.addLayout(form)
        lay.addWidget(_buttons(self, "Split"))

    def _browse(self):
        f = QFileDialog.getExistingDirectory(self, "Choose folder", self.folder.text())
        if f:
            self.folder.setText(f)

    def groups(self):
        n = self.n
        if self.rb["each"].isChecked():
            return [[i] for i in range(n)]
        if self.rb["every"].isChecked():
            k = self.every.value()
            return [list(range(i, min(n, i + k))) for i in range(0, n, k)]
        if self.rb["bookmarks"].isChecked():
            starts = sorted({t[2] - 1 for t in self.toc if t[0] == 1 and 1 <= t[2] <= n})
            if not starts or starts[0] != 0:
                starts.insert(0, 0)
            return [list(range(s, e)) for s, e in zip(starts, starts[1:] + [n])]
        out = []
        for part in self.ranges.text().replace("،", ",").split(","):
            if part.strip():
                out.append(parse_pages(part, n))
        return out

    def run(self):
        """Create the files. Returns the list of paths."""
        groups = self.groups()
        folder = Path(self.folder.text())
        folder.mkdir(parents=True, exist_ok=True)
        base = Path(self.name).stem if self.name else "document"
        paths = []
        with pymupdf.open(stream=self.data, filetype="pdf") as src:
            for k, g in enumerate(groups, 1):
                out = pymupdf.open()
                for p in g:
                    out.insert_pdf(src, from_page=p, to_page=p)
                label = f"{g[0] + 1}" if len(g) == 1 else f"{g[0] + 1}-{g[-1] + 1}"
                path = folder / f"{base}_{k:02d}_p{label}.pdf"
                out.save(str(path), garbage=3, deflate=True)
                out.close()
                paths.append(str(path))
        return paths


class MergeDialog(QDialog):
    def __init__(self, parent, files=()):
        super().__init__(parent)
        self.setWindowTitle("Merge PDF files")
        self.setMinimumSize(520, 360)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Files are joined in this order (drag to reorder):"))
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        for f in files:
            self._add(f)
        lay.addWidget(self.list)
        row = QHBoxLayout()
        for text, fn in (("Add files…", self.add), ("Remove", self.remove)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        lay.addWidget(_buttons(self, "Merge"))

    def _add(self, f):
        it = QListWidgetItem(Path(f).name)
        it.setData(Qt.UserRole, f)
        it.setToolTip(f)
        self.list.addItem(it)

    def add(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Add PDF files", "", "PDF files (*.pdf)")
        for f in fs:
            self._add(f)

    def remove(self):
        for it in self.list.selectedItems():
            self.list.takeItem(self.list.row(it))

    def files(self):
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]


def merge_files(files, out_path):
    out = pymupdf.open()
    for f in files:
        with pymupdf.open(f) as s:
            if s.needs_pass:
                raise ValueError(f"{Path(f).name} is password protected")
            out.insert_pdf(s)
    out.save(out_path, garbage=3, deflate=True)
    out.close()


# --------------------------------------------------------------------------
# export images
# --------------------------------------------------------------------------
class ExportImagesDialog(QDialog):
    def __init__(self, parent, n, cur):
        super().__init__(parent)
        self.setWindowTitle("Export pages as images")
        self.n = n
        lay = QFormLayout(self)
        self.pages = QLineEdit(f"1-{n}" if n > 1 else "1")
        self.dpi = QComboBox()
        self.dpi.addItems(["72", "100", "150", "200", "300", "600"])
        self.dpi.setCurrentText("150")
        self.fmt = QComboBox()
        self.fmt.addItems(["PNG", "JPG"])
        self.folder = QLineEdit(str(Path.home() / "Pictures"))
        b = QPushButton("Browse…")
        b.clicked.connect(lambda: self.folder.setText(QFileDialog.getExistingDirectory(self, "Folder", self.folder.text()) or self.folder.text()))
        h = QHBoxLayout()
        h.addWidget(self.folder)
        h.addWidget(b)
        lay.addRow("Pages", self.pages)
        lay.addRow("Resolution (dpi)", self.dpi)
        lay.addRow("Format", self.fmt)
        lay.addRow("Save in", h)
        lay.addRow(_buttons(self, "Export"))

    def run(self, data, base, parent):
        pages = parse_pages(self.pages.text(), self.n)
        dpi = int(self.dpi.currentText())
        ext = self.fmt.currentText().lower()
        folder = Path(self.folder.text())
        folder.mkdir(parents=True, exist_ok=True)
        prog = QProgressDialog("Exporting…", "Cancel", 0, len(pages), parent)
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(0)
        count = 0
        with pymupdf.open(stream=data, filetype="pdf") as d:
            for k, p in enumerate(pages):
                prog.setValue(k)
                QApplication.processEvents()
                if prog.wasCanceled():
                    break
                d[p].get_pixmap(dpi=dpi, alpha=False).save(str(folder / f"{base}_p{p + 1:03d}.{ext}"))
                count += 1
        prog.setValue(len(pages))
        return count, str(folder)


# --------------------------------------------------------------------------
# print
# --------------------------------------------------------------------------
class PrintOptions(QDialog):
    def __init__(self, parent, n, cur):
        super().__init__(parent)
        self.setWindowTitle("Print")
        self.n, self.cur = n, cur
        lay = QVBoxLayout(self)
        box = QFormLayout()
        self.rng = QComboBox()
        self.rng.addItems(["All pages", "Current page", "Pages…"])
        self.txt = QLineEdit()
        self.txt.setPlaceholderText("e.g. 1-3, 7")
        self.txt.setEnabled(False)
        self.rng.currentIndexChanged.connect(lambda i: self.txt.setEnabled(i == 2))
        self.scale = QComboBox()
        self.scale.addItems(["Fit to paper", "Actual size (100%)", "Custom %"])
        self.pct = QSpinBox()
        self.pct.setRange(5, 400)
        self.pct.setValue(100)
        self.pct.setSuffix(" %")
        self.pct.setEnabled(False)
        self.scale.currentIndexChanged.connect(lambda i: self.pct.setEnabled(i == 2))
        self.auto = QCheckBox("Choose portrait / landscape automatically for each page")
        self.auto.setChecked(True)
        self.center = QCheckBox("Centre on the paper")
        self.center.setChecked(True)
        self.gray = QCheckBox("Print in black & white")
        box.addRow("Range", self.rng)
        box.addRow("", self.txt)
        box.addRow("Scale", self.scale)
        box.addRow("", self.pct)
        lay.addLayout(box)
        for c in (self.auto, self.center, self.gray):
            lay.addWidget(c)
        lay.addWidget(_buttons(self, "Next: choose printer…"))

    def pages(self):
        i = self.rng.currentIndex()
        if i == 0:
            return list(range(self.n))
        if i == 1:
            return [self.cur]
        return parse_pages(self.txt.text(), self.n)


def print_pdf(parent, data, cur_page, title):
    with pymupdf.open(stream=data, filetype="pdf") as d:
        n = len(d)
    opt = PrintOptions(parent, n, cur_page)
    while True:
        if opt.exec() != QDialog.Accepted:
            return False
        try:
            pages = opt.pages()
            break
        except ValueError as ex:
            QMessageBox.warning(parent, APP_NAME, str(ex))
    printer = QPrinter(QPrinter.HighResolution)
    printer.setDocName(title)
    dlg = QPrintDialog(printer, parent)
    if dlg.exec() != QDialog.Accepted:
        return False
    from PySide6.QtGui import QPageLayout
    res = printer.resolution()
    painter = QPainter()
    if not painter.begin(printer):
        QMessageBox.warning(parent, APP_NAME, "Could not start the printer.")
        return False
    prog = QProgressDialog("Printing…", "Cancel", 0, len(pages), parent)
    prog.setWindowModality(Qt.WindowModal)
    prog.setMinimumDuration(0)
    with pymupdf.open(stream=data, filetype="pdf") as d:
        for k, p in enumerate(pages):
            prog.setValue(k)
            QApplication.processEvents()
            if prog.wasCanceled():
                break
            pg = d[p]
            w_pt, h_pt = pg.rect.width, pg.rect.height
            if opt.auto.isChecked():
                printer.setPageOrientation(QPageLayout.Landscape if w_pt > h_pt else QPageLayout.Portrait)
            if k > 0:
                printer.newPage()
            area = printer.pageRect(QPrinter.DevicePixel)
            pw, ph = w_pt / 72 * res, h_pt / 72 * res          # page size in printer pixels at 100 %
            mode = opt.scale.currentIndex()
            s = min(area.width() / pw, area.height() / ph) if mode == 0 else (1.0 if mode == 1 else opt.pct.value() / 100)
            tw, th = pw * s, ph * s
            x = area.x() + ((area.width() - tw) / 2 if opt.center.isChecked() else 0)
            y = area.y() + ((area.height() - th) / 2 if opt.center.isChecked() else 0)
            eff_dpi = min(res * s, 300)                          # no need to rasterise above 300 dpi
            pix = pg.get_pixmap(dpi=max(36, eff_dpi), alpha=False,
                                colorspace=pymupdf.csGRAY if opt.gray.isChecked() else pymupdf.csRGB)
            fmt = QImage.Format_Grayscale8 if opt.gray.isChecked() else QImage.Format_RGB888
            img = QImage(pix.samples, pix.width, pix.height, pix.stride, fmt)
            painter.drawImage(QRectF(x, y, tw, th), img)
    painter.end()
    prog.setValue(len(pages))
    return True


# --------------------------------------------------------------------------
# signatures and stamps
# --------------------------------------------------------------------------
def _trim(img, pad=4):
    """Crop transparent borders of an ARGB image."""
    w, h = img.width(), img.height()
    x0, y0, x1, y1 = w, h, -1, -1
    for y in range(h):
        for x in range(w):
            if img.pixelColor(x, y).alpha() > 8:
                x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
    if x1 < 0:
        return img
    return img.copy(max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad) - max(0, x0 - pad), min(h, y1 + pad) - max(0, y0 - pad))


def png_bytes(img):
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


def render_stamp(lines, color, border=True, scale=3):
    """A text stamp as a transparent image. Handles Arabic through Qt text shaping."""
    font = QFont("Arial", 28)
    font.setBold(True)
    fm = QFontMetricsF(font)
    pad = 16 * scale / 3
    big = 1.0 if len(lines) == 1 else 0.55
    fonts = []
    for i, ln in enumerate(lines):
        f = QFont(font)
        f.setPointSizeF(28 if i == 0 else 28 * big)
        fonts.append(f)
    widths = [QFontMetricsF(f).horizontalAdvance(l) for f, l in zip(fonts, lines)]
    heights = [QFontMetricsF(f).height() for f in fonts]
    W, H = max(widths) + 2 * pad, sum(heights) + 2 * pad
    img = QImage(int(W * scale), int(H * scale), QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
    p.scale(scale, scale)
    c = QColor(color)
    p.setPen(QPen(c, 4))
    if border:
        p.drawRoundedRect(QRectF(3, 3, W - 6, H - 6), 10, 10)
    y = pad
    for f, l, h in zip(fonts, lines, heights):
        p.setFont(f)
        p.setPen(c)
        p.drawText(QRectF(0, y, W, h), Qt.AlignCenter, l)
        y += h
    p.end()
    return img


PRESETS = [("APPROVED", "#1E8E3E"), ("REJECTED", "#C5221F"), ("DRAFT", "#5F6368"), ("CONFIDENTIAL", "#C5221F"),
           ("FOR CONSTRUCTION", "#1A73E8"), ("FOR REVIEW", "#E37400"), ("AS BUILT", "#1E8E3E"),
           ("VOID", "#C5221F"), ("معتمد", "#1E8E3E"), ("مرفوض", "#C5221F")]


class SignaturePad(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(440, 170)
        self.strokes, self.cur = [], None
        self.pen_color = QColor("#10206B")

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), Qt.white)
        p.setPen(QPen(QColor("#CCCCCC"), 1, Qt.DashLine))
        p.drawLine(15, self.height() - 40, self.width() - 15, self.height() - 40)
        p.setPen(QPen(self.pen_color, 2.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for s in self.strokes + ([self.cur] if self.cur else []):
            path = QPainterPath(s[0])
            for q in s[1:]:
                path.lineTo(q)
            p.drawPath(path)
            if len(s) == 1:
                p.drawPoint(s[0])

    def mousePressEvent(self, e):
        self.cur = [e.position()]

    def mouseMoveEvent(self, e):
        if self.cur is not None:
            self.cur.append(e.position())
            self.update()

    def mouseReleaseEvent(self, e):
        if self.cur:
            self.strokes.append(self.cur)
        self.cur = None
        self.update()

    def clear(self):
        self.strokes, self.cur = [], None
        self.update()

    def image(self):
        if not self.strokes:
            return None
        sc = 3
        img = QImage(self.width() * sc, self.height() * sc, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(sc, sc)
        p.setPen(QPen(self.pen_color, 2.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for s in self.strokes:
            path = QPainterPath(s[0])
            for q in s[1:]:
                path.lineTo(q)
            p.drawPath(path)
            if len(s) == 1:
                p.drawPoint(s[0])
        p.end()
        return _trim(img)


class DrawSignatureDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Draw your signature")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Sign with the mouse, pen or finger:"))
        self.pad = SignaturePad()
        lay.addWidget(self.pad)
        row = QHBoxLayout()
        self.col = color_button("#10206B")
        self.col.changed.connect(self._col)
        clr = QPushButton("Clear")
        clr.clicked.connect(self.pad.clear)
        row.addWidget(QLabel("Ink"))
        row.addWidget(self.col)
        row.addWidget(clr)
        row.addStretch()
        lay.addLayout(row)
        lay.addWidget(_buttons(self, "Save signature"))

    def _col(self):
        r, g, b = self.col.color()
        self.pad.pen_color = QColor.fromRgbF(r, g, b)
        self.pad.update()


class TextStampDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("New text stamp")
        self.setMinimumWidth(360)
        lay = QFormLayout(self)
        self.text = QLineEdit("APPROVED")
        self.date = QCheckBox("Add today's date")
        self.date.setChecked(True)
        self.extra = QLineEdit()
        self.extra.setPlaceholderText("Optional second line, e.g. name / company")
        self.border = QCheckBox("Frame")
        self.border.setChecked(True)
        self.col = color_button("#1E8E3E")
        self.prev = QLabel()
        self.prev.setAlignment(Qt.AlignCenter)
        self.prev.setMinimumHeight(90)
        for w in (self.text, self.extra):
            w.textChanged.connect(self.update_preview)
        self.date.toggled.connect(self.update_preview)
        self.border.toggled.connect(self.update_preview)
        self.col.changed.connect(self.update_preview)
        lay.addRow("Text", self.text)
        lay.addRow("", self.extra)
        lay.addRow("", self.date)
        lay.addRow("", self.border)
        lay.addRow("Colour", self.col)
        lay.addRow(self.prev)
        lay.addRow(_buttons(self, "Save stamp"))
        self.update_preview()

    def lines(self):
        out = [self.text.text().strip() or " "]
        if self.extra.text().strip():
            out.append(self.extra.text().strip())
        if self.date.isChecked():
            out.append(datetime.date.today().strftime("%d/%m/%Y"))
        return out

    def image(self):
        r, g, b = self.col.color()
        return render_stamp(self.lines(), QColor.fromRgbF(r, g, b), self.border.isChecked())

    def update_preview(self):
        pm = QPixmap.fromImage(self.image())
        self.prev.setPixmap(pm.scaled(300, 90, Qt.KeepAspectRatio, Qt.SmoothTransformation))


class StampLibrary(QDialog):
    """Pick a signature / stamp to place on the page. Own items are stored in the app data folder."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Signatures & stamps")
        self.setMinimumSize(560, 460)
        self.chosen = None          # (png bytes, aspect)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Choose one, then click on the page where it should go."))
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(QSize(150, 70))
        self.list.setGridSize(QSize(170, 100))
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setMovement(QListWidget.Static)
        self.list.itemDoubleClicked.connect(lambda *_: self.accept())
        lay.addWidget(self.list)
        row = QHBoxLayout()
        for text, fn in (("Draw signature…", self.draw), ("Import image…", self.import_image),
                         ("New text stamp…", self.new_stamp), ("New round stamp…", self.new_round),
                         ("Delete", self.delete)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        lay.addLayout(row)
        bb = _buttons(self, "Place on page")
        lay.addWidget(bb)
        self.reload()

    # -- storage ------------------------------------------------------------
    def folder(self):
        return sub_dir("stamps")

    def reload(self):
        self.list.clear()
        for f in sorted(self.folder().glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True):
            img = QImage(str(f))
            it = QListWidgetItem(self._icon(img), f.stem)
            it.setData(Qt.UserRole, str(f))
            it.setToolTip("Saved by you")
            self.list.addItem(it)
        for text, col in PRESETS:
            img = render_stamp([text], QColor(col))
            it = QListWidgetItem(self._icon(img), text)
            it.setData(Qt.UserRole, "preset:" + text + "|" + col)
            self.list.addItem(it)
        self.list.setCurrentRow(0)

    @staticmethod
    def _icon(img):
        from PySide6.QtGui import QIcon
        bg = QPixmap(150, 70)
        bg.fill(QColor("white"))
        p = QPainter(bg)
        pm = QPixmap.fromImage(img).scaled(142, 62, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p.drawPixmap((150 - pm.width()) // 2, (70 - pm.height()) // 2, pm)
        p.end()
        return QIcon(bg)

    def _save(self, img, base):
        name = base
        k = 1
        while (self.folder() / f"{name}.png").exists():
            k += 1
            name = f"{base} {k}"
        img.save(str(self.folder() / f"{name}.png"))
        self.reload()

    def draw(self):
        d = DrawSignatureDialog(self)
        if d.exec() == QDialog.Accepted:
            img = d.pad.image()
            if img:
                self._save(img, "Signature")

    def import_image(self):
        f, _ = QFileDialog.getOpenFileName(self, "Signature or stamp image", "", "Images (*.png *.jpg *.jpeg *.bmp)")
        if not f:
            return
        img = QImage(f).convertToFormat(QImage.Format_ARGB32)
        if not img.hasAlphaChannel() or img.pixelColor(0, 0).alpha() == 255:
            if QMessageBox.question(self, APP_NAME, "Make the white background transparent?") == QMessageBox.Yes:
                for y in range(img.height()):
                    for x in range(img.width()):
                        c = img.pixelColor(x, y)
                        lum = (c.red() + c.green() + c.blue()) / 3
                        if lum > 235:
                            c.setAlpha(0)
                        elif lum > 170:
                            c.setAlpha(int((235 - lum) / 65 * 255))
                        img.setPixelColor(x, y, c)
                img = _trim(img)
        self._save(img, Path(f).stem)

    def new_stamp(self):
        d = TextStampDialog(self)
        if d.exec() == QDialog.Accepted:
            self._save(d.image(), d.text.text().strip()[:30] or "Stamp")

    def new_round(self):
        d = RoundStampDialog(self)
        if d.exec() == QDialog.Accepted:
            self._save(d.image(), (d.top.text().strip() or d.center.toPlainText().strip() or "Round stamp")[:30])

    def delete(self):
        it = self.list.currentItem()
        if it and not it.data(Qt.UserRole).startswith("preset:"):
            try:
                os.remove(it.data(Qt.UserRole))
            except OSError:
                pass
            self.reload()

    def accept(self):
        it = self.list.currentItem()
        if not it:
            return
        key = it.data(Qt.UserRole)
        if key.startswith("preset:"):
            text, col = key[7:].split("|")
            img = render_stamp([text], QColor(col))
        else:
            img = QImage(key)
        self.chosen = (png_bytes(img), img.width() / max(1, img.height()))
        super().accept()


REVIEW_STAMPS = [("approved", "APPROVED", "معتمد", "#1E7B34"),
                 ("noted", "APPROVED AS NOTED", "معتمد مع الملاحظات", "#1A5FB4"),
                 ("revise", "REVISE & RESUBMIT", "يعدَّل ويعاد تقديمه", "#C66A00"),
                 ("rejected", "REJECTED", "مرفوض", "#B00020"),
                 ("info", "FOR INFORMATION", "للاطلاع", "#555555")]


def review_stamp_png(key, name=""):
    """A review stamp: decision in English and Arabic, then the date and the reviewer."""
    _, en, ar_, col = next(s for s in REVIEW_STAMPS if s[0] == key)
    last = datetime.date.today().strftime("%d/%m/%Y") + (f"  ·  {name}" if name else "")
    img = render_stamp([en, ar_, last], QColor(col), border=True)
    return png_bytes(img), img.width() / img.height()


def date_stamp_png():
    """Today's date as a ready stamp."""
    img = render_stamp([datetime.date.today().strftime("%d/%m/%Y")], QColor("#1A1A1A"), border=True)
    return png_bytes(img), img.width() / img.height()


# --------------------------------------------------------------------------
# scale
# --------------------------------------------------------------------------
class CalibrateDialog(QDialog):
    def __init__(self, parent, paper_pts, unit):
        super().__init__(parent)
        self.setWindowTitle("Calibrate scale")
        self.pts = paper_pts
        lay = QFormLayout(self)
        lay.addRow(QLabel(f"You measured {paper_pts:.1f} pt ({paper_pts * eng.PT_MM:.1f} mm on paper).\n"
                          "Type its real length on the drawing (e.g. a known dimension):"))
        self.val = QDoubleSpinBox()
        self.val.setRange(0.0001, 1e9)
        self.val.setDecimals(4)
        self.val.setValue(1.0)
        self.unit = QComboBox()
        self.unit.addItems(list(eng.UNITS))
        self.unit.setCurrentText(unit)
        row = QHBoxLayout()
        row.addWidget(self.val)
        row.addWidget(self.unit)
        lay.addRow("Real length", row)
        self.all = QCheckBox("Use for all pages")
        lay.addRow(self.all)
        lay.addRow(_buttons(self, "Set scale"))

    def result_scale(self):
        mm = self.val.value() * eng.UNITS[self.unit.currentText()]
        return mm / self.pts, self.unit.currentText(), self.all.isChecked()


class RatioDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Drawing scale")
        lay = QFormLayout(self)
        lay.addRow(QLabel("The drawing is printed at the scale:"))
        self.combo = QComboBox()
        self.combo.setEditable(True)
        self.combo.addItems([f"1:{r}" for r in eng.RATIOS])
        self.combo.setCurrentText("1:100")
        lay.addRow("Scale", self.combo)
        self.all = QCheckBox("Use for all pages")
        self.all.setChecked(True)
        lay.addRow(self.all)
        lay.addRow(QLabel("Tip: if the sheet was scaled when it was plotted, use Calibrate instead."))
        lay.addRow(_buttons(self, "Set scale"))

    def result_scale(self):
        t = self.combo.currentText().replace(" ", "")
        a, _, b = t.partition(":")
        try:
            n = float(b) / float(a) if b else float(a)
        except ValueError:
            raise ValueError("Write the scale like 1:100")
        if n <= 0:
            raise ValueError("Write the scale like 1:100")
        return n * eng.PT_MM, self.all.isChecked()


# --------------------------------------------------------------------------
# properties
# --------------------------------------------------------------------------
class PropertiesDialog(QDialog):
    def __init__(self, parent, viewer):
        super().__init__(parent)
        self.setWindowTitle("Document properties")
        self.setMinimumWidth(460)
        doc = viewer.doc
        md = doc.metadata or {}
        lay = QFormLayout(self)
        size = os.path.getsize(viewer.path) if viewer.path and os.path.exists(viewer.path) else 0
        sizes = {}
        for i, pg in enumerate(doc):
            r = pg.mediabox
            sizes.setdefault(page_size_name(r.width, r.height), []).append(i + 1)
        rows = [("File", viewer.path or ""), ("Size", human_size(size)), ("Pages", str(len(doc))),
                ("Title", md.get("title", "")), ("Author", md.get("author", "")),
                ("Subject", md.get("subject", "")), ("Creator", md.get("creator", "")),
                ("Producer", md.get("producer", "")), ("Created", md.get("creationDate", "")),
                ("Modified", md.get("modDate", "")), ("PDF version", md.get("format", "")),
                ("Layers", str(len(viewer.layers()))),
                ("Markups", str(len(viewer.list_markups())))]
        for k, v in rows:
            lab = QLabel(v)
            lab.setWordWrap(True)
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addRow(k, lab)
        for name, pages in sizes.items():
            txt = ", ".join(map(str, pages[:12])) + (" …" if len(pages) > 12 else "")
            lay.addRow("Page size", QLabel(f"{name}   (pages {txt})"))
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.Close).clicked.connect(self.accept)
        lay.addRow(bb)


# --------------------------------------------------------------------------
# PDF -> Word in the background
# --------------------------------------------------------------------------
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
# translation
# --------------------------------------------------------------------------
_KEEP = []   # running threads must not be garbage collected


class TranslateThread(QThread):
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, text, src, dst, key=None):
        super().__init__()
        self.text, self.src, self.dst, self.key = text, src, dst, key

    def run(self):
        try:
            import translate
            self.done.emit(translate.translate(self.text, self.src, self.dst, self.key))
        except Exception as ex:  # noqa: BLE001
            self.failed.emit(str(ex))


class TranslateDialog(QDialog):
    REPLACE, NOTE = 10, 11

    def __init__(self, parent, text, can_replace=True, store=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("Translate")
        self.setMinimumSize(560, 430)
        self.text = text
        self.result = ""
        self.thread_ = None
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.direction = QComboBox()
        self.direction.addItem("English → Arabic", ("en", "ar"))
        self.direction.addItem("Arabic → English", ("ar", "en"))
        if sum(1 for c in text if "؀" <= c <= "ۿ") > len(text) / 3:
            self.direction.setCurrentIndex(1)
        self.direction.currentIndexChanged.connect(self.run)
        row.addWidget(QLabel("Translate:"))
        row.addWidget(self.direction)
        row.addStretch()
        self.b_key = QPushButton("Google API key…")
        self.b_key.setToolTip("Use the official Google Cloud Translation service with your own key")
        self.b_key.clicked.connect(self.set_key)
        row.addWidget(self.b_key)
        lay.addLayout(row)
        self.src = QPlainTextEdit(text)
        self.src.setReadOnly(True)
        self.dst = QPlainTextEdit()
        self.dst.setReadOnly(True)
        f = self.dst.font()
        f.setPointSize(f.pointSize() + 2)
        self.dst.setFont(f)
        lay.addWidget(QLabel("Original"))
        lay.addWidget(self.src, 1)
        lay.addWidget(QLabel("Translation"))
        lay.addWidget(self.dst, 1)
        self.status = QLabel("")
        lay.addWidget(self.status)
        row = QHBoxLayout()
        self.b_copy = QPushButton("Copy translation")
        self.b_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.result))
        self.b_rep = QPushButton("Replace text in file")
        self.b_rep.clicked.connect(lambda: self.done(self.REPLACE))
        self.b_rep.setEnabled(False)
        self.b_note = QPushButton("Add as note")
        self.b_note.clicked.connect(lambda: self.done(self.NOTE))
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        for b in (self.b_copy, self.b_rep, self.b_note):
            b.setEnabled(False)
            row.addWidget(b)
        row.addStretch()
        row.addWidget(close)
        lay.addLayout(row)
        self.can_replace = can_replace
        self.run()

    def run(self):
        src, dst = self.direction.currentData()
        self.result = ""
        self.dst.setPlainText("")
        self.dst.setLayoutDirection(Qt.RightToLeft if dst == "ar" else Qt.LeftToRight)
        for b in (self.b_copy, self.b_rep, self.b_note):
            b.setEnabled(False)
        self.status.setText("Translating…")
        key = (self.store.get("google_key") or None) if self.store else None
        self.status.setText("Translating… (Google API)" if key else "Translating…")
        th = TranslateThread(self.text, src, dst, key)
        _KEEP.append(th)
        th.finished.connect(lambda th=th: _KEEP.remove(th) if th in _KEEP else None)
        self.thread_ = th
        th.done.connect(lambda t, th=th: self._done(t, th))
        th.failed.connect(lambda m, th=th: self._failed(m, th))
        th.start()

    def set_key(self):
        if not self.store:
            return
        from PySide6.QtWidgets import QInputDialog
        cur = self.store.get("google_key") or ""
        k, ok = QInputDialog.getText(self, "Google Cloud Translation",
                                     "Paste your API key (leave empty to use the free service):",
                                     QLineEdit.Password, cur)
        if ok:
            self.store.set("google_key", k.strip())
            self.store.save()
            self.run()

    def _done(self, t, th):
        if th is not self.thread_:
            return
        self.result = t
        self.dst.setPlainText(t)
        self.status.setText("")
        self.b_copy.setEnabled(True)
        self.b_note.setEnabled(True)
        self.b_rep.setEnabled(self.can_replace)

    def _failed(self, m, th):
        if th is self.thread_:
            self.status.setText(m)

    def done(self, r):
        self.thread_ = None
        super().done(r)


# --------------------------------------------------------------------------
# about
# --------------------------------------------------------------------------
class AboutDialog(QDialog):
    def __init__(self, parent, logo):
        super().__init__(parent)
        from util import CREDITS as C, LICENSE_NAME, SOURCE_URL
        from brand import hidpi_pixmap
        self.setWindowTitle("About " + C["product"])
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        lay.setSpacing(6)
        lay.setContentsMargins(28, 22, 28, 16)
        pic = QLabel()
        pic.setPixmap(hidpi_pixmap(logo, 70))
        pic.setAlignment(Qt.AlignCenter)
        lay.addWidget(pic)
        esc = lambda t: t.replace("&", "&amp;").replace("<", "&lt;")
        html_ = (
            f"<div align='center'>"
            f"<div style='font-size:18pt; font-weight:700'>{esc(C['product'])}</div>"
            f"<div style='color:#777'>Version {esc(C['version'])}</div>"
            f"<p style='margin-top:14px; margin-bottom:2px; color:#777'>Developed &amp; Designed by</p>"
            f"<div style='font-size:14pt; font-weight:600'>{esc(C['name_en'])}</div>"
            f"<div>{esc(C['title_en'])}</div>"
            f"<div dir='rtl' style='font-size:13pt; font-weight:600; margin-top:8px'>{esc(C['name_ar'])}</div>"
            f"<div dir='rtl'>{esc(C['title_ar'])}</div>"
            f"<p style='margin-top:12px'>{esc(C['place_en'])}<br>"
            f"Contact: <span dir='ltr'>{esc(C['phone'])}</span></p>"
            f"<p style='margin-top:12px; color:#777'>{esc(C['copyright'])}<br>"
            f"<span style='font-size:9pt'>{esc(C['about'])}</span></p>"
            f"<p style='font-size:9pt; color:#777'>Free software under the {esc(LICENSE_NAME)}. "
            f"Built with PyMuPDF (Artifex Software, AGPL) and Qt for Python (LGPL).<br>"
            f"Source code: <a href='{SOURCE_URL}'>{esc(SOURCE_URL)}</a></p>"
            f"</div>")
        c = QLabel(html_)
        c.setWordWrap(True)
        c.setTextInteractionFlags(Qt.TextBrowserInteraction)
        c.setOpenExternalLinks(True)
        c.setAlignment(Qt.AlignCenter)
        c.setLayoutDirection(Qt.LeftToRight)
        lay.addWidget(c)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.Close).clicked.connect(self.accept)
        lay.addWidget(bb)


# --------------------------------------------------------------------------
# round (circular) stamp
# --------------------------------------------------------------------------
def _arc_path(text, font, r_base, top=True, max_angle=math.radians(150)):
    """Text bent along a circle. The text is shaped first (correct for Arabic), then its outline is bent."""
    path = QPainterPath()
    if not text:
        return path
    f = QFont(font)
    for _ in range(12):
        path = QPainterPath()
        path.addText(0, 0, f, text)
        w = path.boundingRect().width()
        if w <= r_base * max_angle or f.pixelSize() < 8:
            break
        f.setPixelSize(int(f.pixelSize() * 0.92))
    br = path.boundingRect()
    cx = br.center().x()
    for i in range(path.elementCount()):
        e = path.elementAt(i)
        x, y = e.x - cx, e.y
        if top:
            th = -math.pi / 2 + x / r_base
            rad = r_base - y
        else:
            th = math.pi / 2 - x / r_base
            rad = r_base + y
        path.setElementPositionAt(i, rad * math.cos(th), rad * math.sin(th))
    return path


def render_round_stamp(top, center_lines, bottom, color, double=True, stars=True, size=600):
    """A circular stamp: text around the top and bottom, lines in the middle."""
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
    p.translate(size / 2, size / 2)
    c = QColor(color)
    R = size / 2 - 8
    p.setPen(QPen(c, size * 0.018))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(0, 0), R, R)
    inner = R * 0.68
    if double:
        p.setPen(QPen(c, size * 0.009))
        p.drawEllipse(QPointF(0, 0), R * 0.93, R * 0.93)
    p.setPen(QPen(c, size * 0.010))
    p.drawEllipse(QPointF(0, 0), inner, inner)
    band = (R * (0.93 if double else 1.0)) - inner
    f = QFont("Arial")
    f.setBold(True)
    f.setPixelSize(int(band * 0.58))
    fm = QFontMetricsF(f)
    p.setPen(Qt.NoPen)
    p.setBrush(c)
    # top text: baseline a little above the inner circle; bottom text: baseline a little inside the outer ring
    p.drawPath(_arc_path(top, f, inner + band * 0.24, True, math.radians(160 if not bottom else 140)))
    p.drawPath(_arc_path(bottom, f, inner + band * 0.24 + fm.ascent() * 0.75, False, math.radians(110)))
    if stars and top and bottom:
        sf = QFont(f)
        for ang in (0, 180):
            p.save()
            p.rotate(ang)
            star = QPainterPath()
            star.addText(0, 0, sf, "★")
            b = star.boundingRect()
            p.translate(inner + band / 2 - b.center().x() * 0 , 0)
            p.drawPath(star.translated(-b.center().x(), -b.center().y()))
            p.restore()
    # centre lines
    lines = [l for l in center_lines if l.strip()]
    if lines:
        cf = QFont("Arial")
        cf.setBold(True)
        px = inner * (0.42 if len(lines) == 1 else 0.30 if len(lines) == 2 else 0.22)
        cf.setPixelSize(int(px))
        fmc = QFontMetricsF(cf)
        widest = max(fmc.horizontalAdvance(l) for l in lines)
        if widest > inner * 1.6:
            cf.setPixelSize(int(px * inner * 1.6 / widest))
            fmc = QFontMetricsF(cf)
        h = fmc.height()
        y = -h * len(lines) / 2
        p.setFont(cf)
        p.setPen(c)
        for l in lines:
            p.drawText(QRectF(-inner, y, 2 * inner, h), Qt.AlignCenter, l)
            y += h
    p.end()
    return img


class RoundStampDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("New round stamp")
        self.setMinimumWidth(520)
        root = QHBoxLayout(self)
        form = QFormLayout()
        self.top = QLineEdit("D&A ENGINEERING OFFICE")
        self.center = QPlainTextEdit("APPROVED")
        self.center.setFixedHeight(64)
        self.bottom = QLineEdit("BASRA - IRAQ")
        self.date = QCheckBox("Add today's date in the middle")
        self.double = QCheckBox("Double ring")
        self.double.setChecked(True)
        self.stars = QCheckBox("Stars between top and bottom")
        self.stars.setChecked(True)
        self.col = color_button("#1A3E9E")
        form.addRow("Top text", self.top)
        form.addRow("Middle", self.center)
        form.addRow("Bottom text", self.bottom)
        form.addRow("", self.date)
        form.addRow("", self.double)
        form.addRow("", self.stars)
        form.addRow("Colour", self.col)
        form.addRow(_buttons(self, "Save stamp"))
        root.addLayout(form, 1)
        self.prev = QLabel()
        self.prev.setFixedSize(230, 230)
        self.prev.setAlignment(Qt.AlignCenter)
        root.addWidget(self.prev)
        for w in (self.top, self.bottom):
            w.textChanged.connect(self.update_preview)
        self.center.textChanged.connect(self.update_preview)
        for w in (self.date, self.double, self.stars):
            w.toggled.connect(self.update_preview)
        self.col.changed.connect(self.update_preview)
        self.update_preview()

    def image(self):
        r, g, b = self.col.color()
        lines = self.center.toPlainText().split("\n")
        if self.date.isChecked():
            lines.append(datetime.date.today().strftime("%d/%m/%Y"))
        return render_round_stamp(self.top.text().strip(), lines, self.bottom.text().strip(),
                                  QColor.fromRgbF(r, g, b), self.double.isChecked(), self.stars.isChecked())

    def update_preview(self):
        self.prev.setPixmap(QPixmap.fromImage(self.image()).scaled(220, 220, Qt.KeepAspectRatio, Qt.SmoothTransformation))


# --------------------------------------------------------------------------
# images -> PDF
# --------------------------------------------------------------------------
IMG_FILTER = "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.gif *.webp)"
PAGE_SIZES = {"A4": (595.28, 841.89), "A3": (841.89, 1190.55), "A5": (419.53, 595.28), "Letter": (612, 792),
              "Same as image": None}
GRIDS = {1: (1, 1), 2: (1, 2), 3: (1, 3), 4: (2, 2), 6: (2, 3), 8: (2, 4), 9: (3, 3)}


def images_to_pdf(files, page="A4", orient="auto", per_page=1, margin_mm=10, gap_mm=5, fit="fit",
                  rotations=None, captions=False, out=None):
    """Make a PDF from image files. Returns the pymupdf document (also saved to `out` when given)."""
    rotations = rotations or {}
    doc = pymupdf.open()
    mm = 72 / 25.4
    cols, rows = GRIDS.get(per_page, (1, 1))
    for k in range(0, len(files), per_page):
        group = files[k:k + per_page]
        # sizes of the images (after the user's rotation)
        infos = []
        for f in group:
            img = QImage(f)
            if img.isNull():
                raise ValueError(f"Could not read the image: {Path(f).name}")
            rot = rotations.get(f, 0) % 360
            if rot:
                img = img.transformed(QTransform().rotate(rot))
            if img.hasAlphaChannel():   # flatten on white (PDF viewers show transparency differently)
                bg = QImage(img.size(), QImage.Format_RGB32)
                bg.fill(Qt.white)
                qp = QPainter(bg)
                qp.drawImage(0, 0, img)
                qp.end()
                img = bg
            infos.append((f, img))
        size = PAGE_SIZES.get(page)
        if size is None:   # page = image size (one image per page), 150 dpi feel
            f, img = infos[0]
            W, H = img.width() * 72 / 150, img.height() * 72 / 150
            W, H = W + 2 * margin_mm * mm, H + 2 * margin_mm * mm
            c, r = 1, 1
        else:
            w, h = size
            land = False
            if orient == "landscape":
                land = True
            elif orient == "auto":
                if per_page == 1:
                    land = infos[0][1].width() > infos[0][1].height()
                else:
                    land = sum(i.width() > i.height() for _, i in infos) > len(infos) / 2
            W, H = (h, w) if land else (w, h)
            c, r = (rows, cols) if land else (cols, rows)
        pg = doc.new_page(width=W, height=H)
        m, g = margin_mm * mm, gap_mm * mm
        cap_h = 12 if captions else 0
        cw = (W - 2 * m - (c - 1) * g) / c
        ch = (H - 2 * m - (r - 1) * g) / r
        for j, (f, img) in enumerate(infos):
            if size is None and j > 0:
                break
            col, row = j % c, j // c
            cell = pymupdf.Rect(m + col * (cw + g), m + row * (ch + g), m + col * (cw + g) + cw, m + row * (ch + g) + ch - cap_h)
            iw, ih = img.width(), img.height()
            if fit == "fill":
                target = cell
            else:
                s = min(cell.width / iw, cell.height / ih)
                tw, th = iw * s, ih * s
                target = pymupdf.Rect(cell.x0 + (cell.width - tw) / 2, cell.y0 + (cell.height - th) / 2,
                                      cell.x0 + (cell.width - tw) / 2 + tw, cell.y0 + (cell.height - th) / 2 + th)
            data = _jpeg_or_png(img)
            pg.insert_image(target, stream=data, keep_proportion=(fit != "fill"))
            if captions:
                pg.insert_htmlbox(pymupdf.Rect(cell.x0, cell.y1 + 1, cell.x1, cell.y1 + cap_h + 2),
                                  f"<p>{html_escape(Path(f).stem)}</p>",
                                  css="p{margin:0;font-size:8pt;text-align:center;font-family:sans-serif}", scale_low=0)
    if out:
        doc.save(out, garbage=3, deflate=True)
    return doc


def html_escape(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _jpeg_or_png(img):
    """Photos as JPEG (small), drawings / screenshots as PNG (sharp)."""
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    small = img.scaled(64, 64)
    colours = len({small.pixel(x, y) for x in range(small.width()) for y in range(small.height())})
    if colours > 600:
        img.save(buf, "JPEG", 90)
    else:
        img.save(buf, "PNG")
    return bytes(ba)


class ImagesToPdfDialog(QDialog):
    """Pick images, put them in order, choose how many per page, and make a PDF."""

    def __init__(self, parent, files=(), can_insert=False):
        super().__init__(parent)
        self.setWindowTitle("Images to PDF")
        self.resize(900, 600)
        self.rot = {}
        self.insert_into_current = False
        root = QHBoxLayout(self)
        left = QVBoxLayout()
        left.addWidget(QLabel("Drag to change the order. Double-click to rotate."))
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(QSize(120, 120))
        self.list.setGridSize(QSize(140, 160))
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setMovement(QListWidget.Snap)
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.itemDoubleClicked.connect(lambda it: self._rotate([it], 90))
        self.list.model().rowsMoved.connect(lambda *_: self.update_preview())
        left.addWidget(self.list, 1)
        row = QHBoxLayout()
        for text, fn in (("Add images…", self.add), ("Remove", self.remove),
                         ("Rotate ↻", lambda: self._rotate(self.list.selectedItems(), 90)),
                         ("Sort by name", self.sort_name)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        left.addLayout(row)
        root.addLayout(left, 3)

        side = QVBoxLayout()
        form = QFormLayout()
        self.page = QComboBox()
        self.page.addItems(list(PAGE_SIZES))
        self.orient = QComboBox()
        self.orient.addItem("Automatic", "auto")
        self.orient.addItem("Portrait", "portrait")
        self.orient.addItem("Landscape", "landscape")
        self.per = QComboBox()
        for k in GRIDS:
            self.per.addItem(f"{k} per page" if k > 1 else "1 per page", k)
        self.fit = QComboBox()
        self.fit.addItem("Fit (keep proportions)", "fit")
        self.fit.addItem("Fill the cell (stretch)", "fill")
        self.margin = QSpinBox()
        self.margin.setRange(0, 50)
        self.margin.setValue(10)
        self.margin.setSuffix(" mm")
        self.gap = QSpinBox()
        self.gap.setRange(0, 50)
        self.gap.setValue(5)
        self.gap.setSuffix(" mm")
        self.captions = QCheckBox("Write the file name under each image")
        form.addRow("Page size", self.page)
        form.addRow("Orientation", self.orient)
        form.addRow("Layout", self.per)
        form.addRow("Images", self.fit)
        form.addRow("Margins", self.margin)
        form.addRow("Gap", self.gap)
        form.addRow(self.captions)
        side.addLayout(form)
        self.prev = QLabel()
        self.prev.setFixedSize(260, 300)
        self.prev.setAlignment(Qt.AlignCenter)
        self.prev.setStyleSheet("background:#6E6A6A;")
        side.addWidget(self.prev)
        self.info = QLabel("")
        side.addWidget(self.info)
        side.addStretch()
        b = QPushButton("Create PDF…")
        b.setObjectName("primary")
        b.clicked.connect(self.accept)
        side.addWidget(b)
        if can_insert:
            b2 = QPushButton("Add as pages to the open file")
            b2.clicked.connect(self._insert)
            side.addWidget(b2)
        c = QPushButton("Cancel")
        c.clicked.connect(self.reject)
        side.addWidget(c)
        root.addLayout(side, 2)
        for w in (self.page, self.orient, self.per, self.fit):
            w.currentIndexChanged.connect(self.update_preview)
        for w in (self.margin, self.gap):
            w.valueChanged.connect(self.update_preview)
        self.captions.toggled.connect(self.update_preview)
        for f in files:
            self._add_file(f)
        self.update_preview()

    def _insert(self):
        self.insert_into_current = True
        self.accept()

    def _add_file(self, f):
        img = QImage(f)
        if img.isNull():
            return
        it = QListWidgetItem(QIcon(QPixmap.fromImage(img.scaled(240, 240, Qt.KeepAspectRatio, Qt.SmoothTransformation))),
                             Path(f).name)
        it.setData(Qt.UserRole, f)
        it.setToolTip(f)
        self.list.addItem(it)

    def add(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Choose images", "", IMG_FILTER)
        for f in fs:
            self._add_file(f)
        self.update_preview()

    def remove(self):
        for it in self.list.selectedItems():
            self.list.takeItem(self.list.row(it))
        self.update_preview()

    def sort_name(self):
        self.list.sortItems()
        self.update_preview()

    def _rotate(self, items, deg):
        for it in items:
            f = it.data(Qt.UserRole)
            self.rot[f] = (self.rot.get(f, 0) + deg) % 360
            img = QImage(f).transformed(QTransform().rotate(self.rot[f]))
            it.setIcon(QIcon(QPixmap.fromImage(img.scaled(240, 240, Qt.KeepAspectRatio, Qt.SmoothTransformation))))
        self.update_preview()

    def files(self):
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]

    def options(self):
        return dict(page=self.page.currentText(), orient=self.orient.currentData(), per_page=self.per.currentData(),
                    margin_mm=self.margin.value(), gap_mm=self.gap.value(), fit=self.fit.currentData(),
                    rotations=dict(self.rot), captions=self.captions.isChecked())

    def build(self, out=None, preview=False):
        files = self.files()
        if preview:
            files = files[:self.per.currentData() or 1]
        return images_to_pdf(files, out=out, **self.options())

    def update_preview(self, *_):
        per = self.per.currentData()
        same = self.page.currentText() == "Same as image"
        self.per.setEnabled(not same)
        if same and per != 1:
            self.per.setCurrentIndex(0)
            return
        n = self.list.count()
        if not n:
            self.prev.setText("Add images")
            self.info.setText("")
            return
        try:
            d = self.build(preview=True)
            p = d[0]
            z = min(250 / p.rect.width, 290 / p.rect.height)
            pix = p.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False)
            img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
            self.prev.setPixmap(QPixmap.fromImage(img))
            d.close()
        except Exception as ex:  # noqa: BLE001
            self.prev.setText(str(ex))
        pages = n if same else -(-n // per)
        self.info.setText(f"{n} image(s) → {pages} page(s)")


# --------------------------------------------------------------------------
# table
# --------------------------------------------------------------------------
class TableDialog(QDialog):
    """Write a table; afterwards drag a box on the page to place it."""

    def __init__(self, parent, spec=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QTableWidget, QTableWidgetItem
        self._Item = QTableWidgetItem
        self.setWindowTitle("Edit table" if spec else "Insert table")
        self.resize(760, 520)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.rows = QSpinBox()
        self.rows.setRange(1, 60)
        self.rows.setValue(4)
        self.cols = QSpinBox()
        self.cols.setRange(1, 20)
        self.cols.setValue(3)
        self.rows.valueChanged.connect(self._resize)
        self.cols.valueChanged.connect(self._resize)
        top.addWidget(QLabel("Rows"))
        top.addWidget(self.rows)
        top.addWidget(QLabel("Columns"))
        top.addWidget(self.cols)
        top.addSpacing(12)
        self.header = QCheckBox("First row is a header")
        self.header.setChecked(True)
        top.addWidget(self.header)
        self.rtl = QCheckBox("Right to left (Arabic)")
        top.addWidget(self.rtl)
        top.addStretch()
        lay.addLayout(top)
        self.table = QTableWidget(4, 3)
        self.table.horizontalHeader().setSectionsMovable(False)
        self.table.horizontalHeader().setToolTip("Drag the column borders here to change column widths")
        lay.addWidget(self.table, 1)
        ed = QHBoxLayout()
        for text, fn in (("+ Row", lambda: self._insert(True)), ("− Row", lambda: self._remove(True)),
                         ("+ Column", lambda: self._insert(False)), ("− Column", lambda: self._remove(False)),
                         ("Equal widths", self._equal)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            ed.addWidget(b)
        ed.addStretch()
        ed.addWidget(QLabel("Column widths: drag the borders between the column letters"))
        lay.addLayout(ed)
        st = QHBoxLayout()
        self.size = QSpinBox()
        self.size.setRange(5, 40)
        self.size.setValue(10)
        self.size.setSuffix(" pt")
        self.line = color_button("#333333")
        self.head_bg = color_button("#E8D7D7")
        self.width = QDoubleSpinBox()
        self.width.setRange(0.2, 4)
        self.width.setValue(0.8)
        self.width.setSingleStep(0.2)
        self.align = QComboBox()
        self.align.addItem("Text: centre", "center")
        self.align.addItem("Text: start", "start")
        for lab, w in (("Text size", self.size), ("Lines", self.line), ("Line width", self.width),
                       ("Header colour", self.head_bg)):
            st.addWidget(QLabel(lab))
            st.addWidget(w)
        st.addWidget(self.align)
        st.addStretch()
        lay.addLayout(st)
        lay.addWidget(QLabel("Tip: paste cells copied from Excel with Ctrl+V. After OK, drag a box on the page."))
        lay.addWidget(_buttons(self, "Apply" if spec else "Place on page"))
        self.table.installEventFilter(self)
        if spec:
            self.load(spec)

    def load(self, spec):
        cells = spec["cells"]
        self.rows.blockSignals(True)
        self.cols.blockSignals(True)
        self.rows.setValue(len(cells))
        self.cols.setValue(len(cells[0]))
        self.rows.blockSignals(False)
        self.cols.blockSignals(False)
        self._resize()
        for i, row in enumerate(cells):
            for j, v in enumerate(row):
                self.table.setItem(i, j, self._Item(str(v)))
        self.header.setChecked(bool(spec.get("header")))
        self.rtl.setChecked(bool(spec.get("rtl")))
        self.size.setValue(int(spec.get("size", 10)))
        self.width.setValue(float(spec.get("width", 0.8)))
        self.line.c = QColor.fromRgbF(*spec.get("line", (0.2, 0.2, 0.2)))
        self.line.paint()
        self.head_bg.c = QColor.fromRgbF(*spec.get("head_bg", (0.9, 0.85, 0.85)))
        self.head_bg.paint()
        self.align.setCurrentIndex(max(0, self.align.findData(spec.get("align", "center"))))
        colw = spec.get("colw")
        if colw:
            tot = sum(colw) or 1
            avail = max(300, self.table.viewport().width() or 600)
            for j, c in enumerate(colw[:self.table.columnCount()]):
                self.table.setColumnWidth(j, max(30, int(avail * c / tot)))

    def _insert(self, row):
        if row:
            r = self.table.currentRow() + 1 if self.table.currentRow() >= 0 else self.table.rowCount()
            self.table.insertRow(r)
            self.rows.blockSignals(True)
            self.rows.setValue(self.table.rowCount())
            self.rows.blockSignals(False)
        else:
            c = self.table.currentColumn() + 1 if self.table.currentColumn() >= 0 else self.table.columnCount()
            self.table.insertColumn(c)
            self.cols.blockSignals(True)
            self.cols.setValue(self.table.columnCount())
            self.cols.blockSignals(False)

    def _remove(self, row):
        if row and self.table.rowCount() > 1:
            self.table.removeRow(max(0, self.table.currentRow()) if self.table.currentRow() >= 0 else self.table.rowCount() - 1)
            self.rows.blockSignals(True)
            self.rows.setValue(self.table.rowCount())
            self.rows.blockSignals(False)
        elif not row and self.table.columnCount() > 1:
            self.table.removeColumn(self.table.currentColumn() if self.table.currentColumn() >= 0 else self.table.columnCount() - 1)
            self.cols.blockSignals(True)
            self.cols.setValue(self.table.columnCount())
            self.cols.blockSignals(False)

    def _equal(self):
        n = self.table.columnCount()
        w = max(40, (self.table.viewport().width() - 4) // max(1, n))
        for j in range(n):
            self.table.setColumnWidth(j, w)

    def _resize(self):
        self.table.setRowCount(self.rows.value())
        self.table.setColumnCount(self.cols.value())

    def eventFilter(self, obj, e):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeySequence
        if obj is self.table and e.type() == QEvent.KeyPress and e.matches(QKeySequence.Paste):
            self.paste()
            return True
        return super().eventFilter(obj, e)

    def paste(self):
        text = QApplication.clipboard().text()
        if not text:
            return
        rows = [r.split("\t") for r in text.rstrip("\n").split("\n")]
        r0 = max(0, self.table.currentRow())
        c0 = max(0, self.table.currentColumn())
        need_r = r0 + len(rows)
        need_c = c0 + max(len(r) for r in rows)
        if need_r > self.rows.value():
            self.rows.setValue(min(60, need_r))
        if need_c > self.cols.value():
            self.cols.setValue(min(20, need_c))
        for i, r in enumerate(rows):
            for j, v in enumerate(r):
                if r0 + i < self.table.rowCount() and c0 + j < self.table.columnCount():
                    self.table.setItem(r0 + i, c0 + j, self._Item(v.strip()))

    def spec(self):
        cells = []
        for i in range(self.table.rowCount()):
            cells.append([(self.table.item(i, j).text() if self.table.item(i, j) else "")
                          for j in range(self.table.columnCount())])
        return dict(cells=cells, header=self.header.isChecked(), rtl=self.rtl.isChecked(), size=self.size.value(),
                    line=self.line.color(), head_bg=self.head_bg.color(), width=self.width.value(),
                    align=self.align.currentData(),
                    colw=[max(10, self.table.columnWidth(j)) for j in range(self.table.columnCount())])


# --------------------------------------------------------------------------
# image size and position
# --------------------------------------------------------------------------
class ImageSizeDialog(QDialog):
    """Exact size and position of an image, in millimetres from the top-left corner of the page."""
    MM = 72 / 25.4

    def __init__(self, parent, rect, page_size):
        super().__init__(parent)
        self.setWindowTitle("Size and position")
        self.asp = rect.width / max(1e-6, rect.height)
        form = QFormLayout(self)
        self.fields = {}
        pw, ph = page_size
        for key, val, mx in (("x", rect.x0, pw), ("y", rect.y0, ph), ("w", rect.width, pw * 3), ("h", rect.height, ph * 3)):
            sp = QDoubleSpinBox()
            sp.setDecimals(1)
            sp.setRange(-mx / self.MM, mx / self.MM * 2)
            sp.setSuffix(" mm")
            sp.setValue(val / self.MM)
            self.fields[key] = sp
        self.lock = QCheckBox("Keep proportions")
        self.lock.setChecked(True)
        self.angle = QDoubleSpinBox()
        self.angle.setRange(-360, 360)
        self.angle.setDecimals(1)
        self.angle.setSuffix(" °")
        self.angle.setToolTip("Turn the picture around its centre")
        self.fields["w"].valueChanged.connect(lambda v: self._linked("w", v))
        self.fields["h"].valueChanged.connect(lambda v: self._linked("h", v))
        form.addRow("From left", self.fields["x"])
        form.addRow("From top", self.fields["y"])
        form.addRow("Width", self.fields["w"])
        form.addRow("Height", self.fields["h"])
        form.addRow(self.lock)
        form.addRow("Rotate by", self.angle)
        form.addRow(_buttons(self, "Apply"))
        self._busy = False

    def _linked(self, key, v):
        if self._busy or not self.lock.isChecked():
            return
        self._busy = True
        other = "h" if key == "w" else "w"
        self.fields[other].setValue(v / self.asp if key == "w" else v * self.asp)
        self._busy = False

    def rect(self):
        f = {k: s.value() * self.MM for k, s in self.fields.items()}
        return pymupdf.Rect(f["x"], f["y"], f["x"] + max(1, f["w"]), f["y"] + max(1, f["h"]))
