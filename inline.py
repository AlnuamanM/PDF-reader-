"""Direct text editing on the page: a text box with a small formatting bar, placed right on the document."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut, QTextOption
from PySide6.QtWidgets import (QColorDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSpinBox,
                               QToolButton, QVBoxLayout)

from util import is_rtl

QT_FAMILY = {"serif": "Times New Roman", "monospace": "Courier New", "sans-serif": "Arial"}


def _rgb(c):
    return QColor(int(c[0] * 255), int(c[1] * 255), int(c[2] * 255))


class InlineEditor(QFrame):
    BAR_H = 34

    def __init__(self, viewer, idx, rect, text, style, mode, fill):
        super().__init__(viewer.pages[idx])
        self.viewer, self.idx, self.mode = viewer, idx, mode
        self.pt = QRectF(rect)                 # page coordinates (points), screen orientation
        self.style = dict(style)
        self.fill = fill or (1, 1, 1)
        self.sel = None
        self.setObjectName("inline")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        bar = QFrame()
        bar.setObjectName("inlineBar")
        bar.setFixedHeight(self.BAR_H)
        h = QHBoxLayout(bar)
        h.setContentsMargins(6, 2, 6, 2)
        h.setSpacing(4)
        h.addWidget(QLabel("Size"))
        self.size = QSpinBox()
        self.size.setRange(4, 300)
        self.size.setValue(int(round(self.style["size"])))
        self.size.setFixedWidth(56)
        self.size.valueChanged.connect(self._style_changed)
        h.addWidget(self.size)
        self.bold = QToolButton()
        self.bold.setText("B")
        f = self.bold.font()
        f.setBold(True)
        self.bold.setFont(f)
        self.bold.setCheckable(True)
        self.bold.setChecked(self.style["bold"])
        self.italic = QToolButton()
        self.italic.setText("I")
        f = self.italic.font()
        f.setItalic(True)
        self.italic.setFont(f)
        self.italic.setCheckable(True)
        self.italic.setChecked(self.style["italic"])
        for b in (self.bold, self.italic):
            b.setFixedSize(26, 26)
            b.toggled.connect(self._style_changed)
            h.addWidget(b)
        self.color_btn = QPushButton()
        self.color_btn.setFixedSize(26, 26)
        self.color_btn.setToolTip("Text colour")
        self.color_btn.clicked.connect(self._pick_color)
        h.addWidget(self.color_btn)
        h.addStretch()
        ok = QPushButton("✓ Done")
        ok.setObjectName("primary")
        ok.setToolTip("Apply (Ctrl+Enter)")
        ok.clicked.connect(lambda: self.viewer.close_inline(True))
        cancel = QPushButton("Cancel")
        cancel.setToolTip("Cancel (Esc)")
        cancel.clicked.connect(lambda: self.viewer.close_inline(False))
        h.addWidget(ok)
        h.addWidget(cancel)
        bar.setStyleSheet("QFrame#inlineBar { background: palette(window); border: 1px solid palette(mid); }")
        lay.addWidget(bar)

        self.edit = QPlainTextEdit()
        self.edit.setFrameShape(QFrame.NoFrame)
        self.edit.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.edit.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.edit.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.edit.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.edit.document().setDocumentMargin(0)
        self.edit.setPlainText(text)
        self.edit.textChanged.connect(self._changed)
        lay.addWidget(self.edit)

        QShortcut(QKeySequence("Ctrl+Return"), self, activated=lambda: self.viewer.close_inline(True))
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=lambda: self.viewer.close_inline(True))
        QShortcut(QKeySequence("Escape"), self, activated=lambda: self.viewer.close_inline(False))
        self.show()
        self._style_changed()
        self.reposition()
        self.edit.setFocus()
        if mode == "edit":
            self.edit.selectAll()

    # ---- look ----
    def _pick_color(self):
        c = QColorDialog.getColor(_rgb(self.style["color"]), self, "Text colour")
        if c.isValid():
            self.style["color"] = (c.redF(), c.greenF(), c.blueF())
            self._style_changed()
        self.edit.setFocus()

    def _style_changed(self, *_):
        self.style["size"] = float(self.size.value())
        self.style["bold"] = self.bold.isChecked()
        self.style["italic"] = self.italic.isChecked()
        c = _rgb(self.style["color"])
        self.color_btn.setStyleSheet(f"background:{c.name()}; border:1px solid #888; border-radius:4px;")
        z = self.viewer.zoom
        f = QFont(QT_FAMILY.get(self.style.get("family", "sans-serif"), "Arial"))
        f.setPixelSize(max(6, int(round(self.style["size"] * z))))
        f.setBold(self.style["bold"])
        f.setItalic(self.style["italic"])
        self.edit.setFont(f)
        fill = _rgb(self.fill)
        self.edit.setStyleSheet(f"QPlainTextEdit {{ background: {fill.name()}; color: {c.name()}; "
                                f"selection-background-color: #3390FF; selection-color: white; }}")
        self.reposition()

    def _changed(self):
        t = self.edit.toPlainText()
        rtl = is_rtl(t)
        opt = self.edit.document().defaultTextOption()
        opt.setTextDirection(Qt.RightToLeft if rtl else Qt.LeftToRight)
        opt.setAlignment(Qt.AlignRight if rtl else Qt.AlignLeft)
        self.edit.document().setDefaultTextOption(opt)
        self._fit_height()

    def _fit_height(self):
        z = self.viewer.zoom
        self.edit.document().setTextWidth(self.edit.viewport().width())
        h = self.edit.document().size().height()
        min_h = self.pt.height() * z if self.mode == "edit" else self.style["size"] * 1.5 * z
        self.edit.setFixedHeight(int(max(min_h, h + 4)))
        self.setFixedSize(self.width(), self.BAR_H + self.edit.height())

    def reposition(self):
        """Place the box on the page according to the zoom."""
        z = self.viewer.zoom
        page = self.viewer.pages[self.idx]
        edit_w = max(60, int(self.pt.width() * z))
        w = max(edit_w, 400)
        x = int(self.pt.x() * z)
        x = max(0, min(x, page.width() - w))
        y = int(self.pt.y() * z) - self.BAR_H
        if y < 0:
            y = 0
        self.edit.setFixedWidth(edit_w)
        self.setFixedWidth(w)
        self.move(x, y)
        self._fit_height()
        # keep the edit area exactly where the text is
        self.move(x - (0 if x == int(self.pt.x() * z) else 0), y)
        self.raise_()

    # ---- result ----
    def geometry_pt(self):
        z = self.viewer.zoom
        g = self.edit.mapTo(self.viewer.pages[self.idx], self.edit.rect().topLeft())
        return QRectF(g.x() / z, g.y() / z, self.edit.width() / z, self.edit.height() / z)

    def apply(self):
        self.viewer.inline_apply(self, self.edit.toPlainText(), dict(self.style), self.geometry_pt())
