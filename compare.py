"""Compare two versions of a drawing: overlay in colour.
Red = only in the new version (added), blue = only in the old version (removed), dark = unchanged."""
from pathlib import Path

import numpy as np
import pymupdf
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView,
                               QHBoxLayout, QLabel, QMessageBox, QPushButton, QSpinBox, QVBoxLayout)

from util import APP_NAME


def render_gray(doc, pno, zoom):
    pix = doc[pno].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False)
    a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
    return a.copy()


def overlay(new, old, dx=0, dy=0, mode="overlay"):
    """new/old: gray arrays. old is shifted by dx, dy pixels and cropped / padded to new's size."""
    h, w = new.shape
    b = np.full((h, w), 255, dtype=np.uint8)
    hb, wb = old.shape
    xs0, ys0 = max(0, -dx), max(0, -dy)            # source start in old
    xd0, yd0 = max(0, dx), max(0, dy)              # destination start in canvas
    cw, ch = min(wb - xs0, w - xd0), min(hb - ys0, h - yd0)
    if cw > 0 and ch > 0:
        b[yd0:yd0 + ch, xd0:xd0 + cw] = old[ys0:ys0 + ch, xs0:xs0 + cw]
    if mode == "new":
        rgb = np.dstack([new, new, new])
    elif mode == "old":
        rgb = np.dstack([b, b, b])
    else:
        rgb = np.dstack([b, np.minimum(new, b), new])     # R = old, G = both, B = new
    rgb = np.ascontiguousarray(rgb)
    changed = int(np.count_nonzero(np.abs(new.astype(np.int16) - b.astype(np.int16)) > 80))
    return rgb, changed


def to_qimage(rgb):
    h, w, _ = rgb.shape
    return QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()


class _View(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setRenderHints(QPainter.SmoothPixmapTransform)

    def wheelEvent(self, e):
        f = 1.2 if e.angleDelta().y() > 0 else 1 / 1.2
        self.scale(f, f)


class CompareDialog(QDialog):
    def __init__(self, parent, new_data, new_name, cur_page, other_files=()):
        super().__init__(parent)
        self.setWindowTitle("Compare drawings")
        self.resize(1200, 820)
        self.new_doc = pymupdf.open(stream=new_data, filetype="pdf")
        self.old_doc = None
        self.new_img = self.old_img = None
        self.dx = self.dy = 0
        self.rgb = None
        lay = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(QLabel(f"New: {new_name}  page"))
        self.new_page = QSpinBox()
        self.new_page.setRange(1, len(self.new_doc))
        self.new_page.setValue(cur_page + 1)
        row.addWidget(self.new_page)
        row.addSpacing(16)
        row.addWidget(QLabel("Old version:"))
        self.old_path = QComboBox()
        self.old_path.setEditable(True)
        self.old_path.setMinimumWidth(320)
        self.old_path.addItems([str(p) for p in other_files])
        self.old_path.setCurrentText("")
        row.addWidget(self.old_path, 1)
        b = QPushButton("Browse…")
        b.clicked.connect(self.browse)
        row.addWidget(b)
        row.addWidget(QLabel("page"))
        self.old_page = QSpinBox()
        self.old_page.setRange(1, 9999)
        self.old_page.setValue(cur_page + 1)
        row.addWidget(self.old_page)
        self.dpi = QComboBox()
        for d in (100, 150, 200, 300):
            self.dpi.addItem(f"{d} dpi", d)
        self.dpi.setCurrentIndex(1)
        row.addWidget(self.dpi)
        go = QPushButton("Compare")
        go.setObjectName("primary")
        go.clicked.connect(self.run)
        row.addWidget(go)
        lay.addLayout(row)

        self.view = _View()
        self.scene = QGraphicsScene()
        self.item = QGraphicsPixmapItem()
        self.scene.addItem(self.item)
        self.view.setScene(self.scene)
        lay.addWidget(self.view, 1)

        bottom = QHBoxLayout()
        legend = QLabel("<span style='color:#E00000'>■ Red = added (only in new)</span> &nbsp; "
                        "<span style='color:#0040FF'>■ Blue = removed (only in old)</span> &nbsp; "
                        "■ Dark = unchanged")
        bottom.addWidget(legend)
        bottom.addStretch()
        self.mode = QComboBox()
        self.mode.addItem("Overlay", "overlay")
        self.mode.addItem("New only", "new")
        self.mode.addItem("Old only", "old")
        self.mode.currentIndexChanged.connect(self.compose)
        bottom.addWidget(QLabel("Show"))
        bottom.addWidget(self.mode)
        self.align = QLabel("Align: arrow keys move the old version (Shift = 10 px)")
        bottom.addWidget(self.align)
        for text, fn in (("Fit", self.fit), ("Save image…", self.save_png), ("Save as PDF…", self.save_pdf)):
            btn = QPushButton(text)
            btn.clicked.connect(fn)
            bottom.addWidget(btn)
        lay.addLayout(bottom)
        self.status = QLabel("Choose the older version of this drawing, then press Compare.")
        lay.addWidget(self.status)

    def browse(self):
        f, _ = QFileDialog.getOpenFileName(self, "Older version", "", "PDF files (*.pdf)")
        if f:
            self.old_path.setCurrentText(f)

    def run(self):
        path = self.old_path.currentText().strip()
        if not path or not Path(path).is_file():
            QMessageBox.information(self, APP_NAME, "Choose the PDF of the older version first.")
            return
        try:
            if self.old_doc:
                self.old_doc.close()
            self.old_doc = pymupdf.open(path)
            if self.old_doc.needs_pass:
                raise ValueError("The old file is password protected.")
            pn, po = self.new_page.value() - 1, self.old_page.value() - 1
            if po >= len(self.old_doc):
                raise ValueError(f"The old file has only {len(self.old_doc)} page(s).")
            dpi = self.dpi.currentData()
            zn = dpi / 72
            # cap the picture size for very large sheets
            r = self.new_doc[pn].rect
            while r.width * zn * r.height * zn > 80_000_000 and zn > 0.3:
                zn *= 0.8
            self.new_img = render_gray(self.new_doc, pn, zn)
            # scale the old page so that it has the same width as the new one
            ro = self.old_doc[po].rect
            same = abs(ro.width - r.width) < 1 and abs(ro.height - r.height) < 1
            zo = zn if same else self.new_img.shape[1] / ro.width
            self.old_img = render_gray(self.old_doc, po, zo)
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, APP_NAME, str(ex))
            return
        self.dx = self.dy = 0
        self.compose()
        self.fit()
        self.view.setFocus()

    def compose(self, *_):
        if self.new_img is None:
            return
        self.rgb, changed = overlay(self.new_img, self.old_img, self.dx, self.dy, self.mode.currentData())
        self.item.setPixmap(QPixmap.fromImage(to_qimage(self.rgb)))
        self.scene.setSceneRect(QRectF(self.item.pixmap().rect()))
        total = self.new_img.size
        self.status.setText(f"Changed area: {changed / total * 100:.2f} % of the sheet.   Offset of old version: "
                            f"{self.dx}, {self.dy} px")

    def fit(self):
        if self.item.pixmap().isNull():
            return
        self.view.fitInView(self.item, Qt.KeepAspectRatio)

    def keyPressEvent(self, e):
        step = 10 if e.modifiers() & Qt.ShiftModifier else 1
        moves = {Qt.Key_Left: (-step, 0), Qt.Key_Right: (step, 0), Qt.Key_Up: (0, -step), Qt.Key_Down: (0, step)}
        if e.key() in moves and self.new_img is not None:
            mx, my = moves[e.key()]
            self.dx += mx
            self.dy += my
            self.compose()
            return
        super().keyPressEvent(e)

    def save_png(self):
        if self.rgb is None:
            return
        f, _ = QFileDialog.getSaveFileName(self, "Save comparison", "comparison.png", "PNG (*.png)")
        if f:
            to_qimage(self.rgb).save(f)

    def save_pdf(self):
        if self.rgb is None:
            return
        f, _ = QFileDialog.getSaveFileName(self, "Save comparison", "comparison.pdf", "PDF (*.pdf)")
        if not f:
            return
        pn = self.new_page.value() - 1
        r = self.new_doc[pn].rect
        out = pymupdf.open()
        pg = out.new_page(width=r.width, height=r.height)
        img = to_qimage(self.rgb)
        from dialogs import png_bytes
        pg.insert_image(pg.rect, stream=png_bytes(img))
        out.save(f, deflate=True)
        out.close()

    def done(self, r):
        self.new_doc.close()
        if self.old_doc:
            self.old_doc.close()
        super().done(r)
