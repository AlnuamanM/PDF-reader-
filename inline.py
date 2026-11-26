"""Direct text editing on the page: a text box with a formatting bar, placed right on the document.
The box can be moved (Move handle), widened (right edge) and its font / size / colour changed."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QKeySequence, QShortcut, QTextOption
from PySide6.QtWidgets import (QColorDialog, QComboBox, QFontComboBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QSpinBox, QToolButton, QVBoxLayout, QWidget)

from util import is_rtl

QT_FAMILY = {"serif": "Times New Roman", "monospace": "Courier New", "sans-serif": "Arial"}


def _rgb(c):
    return QColor(int(c[0] * 255), int(c[1] * 255), int(c[2] * 255))


class _Handle(QLabel):
    """Drag this to move the box."""

    def __init__(self, editor):
        super().__init__("⠿ Move")
        self.ed = editor
        self.setCursor(Qt.SizeAllCursor)
        self.setToolTip("Drag to move the text")
        self.setStyleSheet("QLabel { background: #1A73E8; color: white; padding: 0px 6px; font-size: 10px; "
                           "border-radius: 4px; font-weight: 600; }")
        self._start = None

    def mousePressEvent(self, e):
        self._start = (e.globalPosition(), QPointF(self.ed.pt.x(), self.ed.pt.y()))

    def mouseMoveEvent(self, e):
        if self._start:
            d = e.globalPosition() - self._start[0]
            z = self.ed.viewer.zoom
            self.ed.move_to(self._start[1].x() + d.x() / z, self._start[1].y() + d.y() / z)

    def mouseReleaseEvent(self, e):
        self._start = None
        self.ed.edit.setFocus()


class _Grip(QWidget):
    """Thin handle on the right edge: drag to change the width of the text box."""

    def __init__(self, editor):
        super().__init__(editor)
        self.ed = editor
        self.setCursor(Qt.SizeHorCursor)
        self.setToolTip("Drag to change the width")
        self.setStyleSheet("background: rgba(51,144,255,150);")
        self.setFixedWidth(7)
        self._start = None

    def mousePressEvent(self, e):
        self._start = (e.globalPosition().x(), self.ed.pt.width())

    def mouseMoveEvent(self, e):
        if self._start:
            z = self.ed.viewer.zoom
            self.ed.set_width(self._start[1] + (e.globalPosition().x() - self._start[0]) / z)

    def mouseReleaseEvent(self, e):
        self._start = None
        self.ed.edit.setFocus()


class InlineEditor(QFrame):
    BAR_H = 16          # the small move strip above the text box (the formatting bar sits under the ribbon)
    BAR_W = 0

    def __init__(self, viewer, idx, rect, text, style, mode, fill):
        super().__init__(viewer.pages[idx])
        self.viewer, self.idx, self.mode = viewer, idx, mode
        self.pt = QRectF(rect)                 # page coordinates (points), screen orientation
        self.style = dict(style)
        self.fill = fill or (1, 1, 1)
        self.sel = None
        self.orig_text = text
        self.orig_style = dict(style)
        self.moved = False                     # the user placed / resized the box by hand
        self.setObjectName("inline")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        host = getattr(viewer.main, "text_host", None)
        bar = QFrame(host)
        self.bar = bar
        bar.setObjectName("inlineBar")
        bar.setFixedHeight(40)
        rows = QHBoxLayout(bar)
        rows.setContentsMargins(8, 3, 8, 3)
        rows.setSpacing(10)
        h = QHBoxLayout()
        h.setSpacing(4)
        h2 = QHBoxLayout()
        h2.setSpacing(4)
        rows.addLayout(h)
        rows.addLayout(h2)
        self.font_box = QFontComboBox()
        self.font_box.setFixedWidth(170)
        self.font_box.setToolTip("Font (all fonts installed on this computer)")
        shown = self.style.get("font") or self.style.get("font_display") or QT_FAMILY.get(self.style.get("family"), "Arial")
        self.font_box.setCurrentFont(QFont(shown))
        self.font_box.activated.connect(self._font_picked)      # only when the user chooses one
        h.addWidget(self.font_box)
        self.size = QSpinBox()
        self.size.setRange(4, 300)
        self.size.setValue(int(round(self.style["size"])))
        self.size.setFixedWidth(56)
        self.size.setToolTip("Size")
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

        # second row: direction, alignment, digits
        self.dir_box = QComboBox()
        self.dir_box.addItem("Direction: auto", "auto")
        self.dir_box.addItem("Right to left  ←", "rtl")
        self.dir_box.addItem("Left to right  →", "ltr")
        self.dir_box.setCurrentIndex(max(0, self.dir_box.findData(self.style.get("dir", "auto"))))
        self.dir_box.currentIndexChanged.connect(self._style_changed)
        h2.addWidget(self.dir_box)
        self.align_btns = {}
        for key, sym, tip in (("left", "⇤", "Align left"), ("center", "⇔", "Centre"), ("right", "⇥", "Align right"),
                              ("justify", "☰", "Justify")):
            b = QToolButton()
            b.setText(sym)
            b.setToolTip(tip)
            b.setCheckable(True)
            b.setFixedSize(32, 24)
            b.setChecked(self.style.get("align") == key)
            b.clicked.connect(lambda on, k=key: self._set_align(k if on else "auto"))
            self.align_btns[key] = b
            h2.addWidget(b)
        self.digits = QComboBox()
        self.digits.addItem("Digits as typed", "auto")
        self.digits.addItem("Digits 123", "western")
        self.digits.addItem("Digits ١٢٣", "arabic")
        self.digits.setCurrentIndex(max(0, self.digits.findData(self.style.get("digits", "auto"))))
        self.digits.currentIndexChanged.connect(self._style_changed)
        h2.addWidget(self.digits)
        h2.addStretch()
        hint = QLabel("Enter = new line")
        hint.setStyleSheet("color: palette(mid);")
        h2.addWidget(hint)
        bar.setStyleSheet("QFrame#inlineBar { background: palette(base); border-bottom: 1px solid palette(mid); }")
        title = QLabel("Text")
        title.setStyleSheet("font-weight:600;")
        h.insertWidget(0, title)
        if host is not None:
            host.layout().addWidget(bar)
            host.show()
        else:
            lay.addWidget(bar)
        self.handle = _Handle(self)
        self.handle.setFixedHeight(self.BAR_H)
        strip = QHBoxLayout()
        strip.setContentsMargins(0, 0, 0, 0)
        self.hpad = QWidget()
        self.hpad.setFixedWidth(0)
        strip.addWidget(self.hpad)
        strip.addWidget(self.handle)
        strip.addStretch()
        lay.addLayout(strip)

        self.edit = QPlainTextEdit()
        self.edit.setFrameShape(QFrame.NoFrame)
        self.edit.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.edit.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.edit.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.edit.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.edit.document().setDocumentMargin(0)
        self.edit.setPlainText(text)
        self.edit.textChanged.connect(self._changed)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.pad = QWidget()            # keeps the text box exactly where the text goes, even when the bar is moved
        self.pad.setFixedWidth(0)
        self.pad.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(self.pad)
        row.addWidget(self.edit)
        row.addStretch()
        lay.addLayout(row)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.grip = _Grip(self)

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
    def cleanup(self):
        """Remove the formatting bar from under the ribbon."""
        host = getattr(self.viewer.main, "text_host", None)
        self.bar.hide()
        self.bar.deleteLater()
        if host is not None and host.layout().count() <= 1:
            host.hide()

    def _font_picked(self, *_):
        self.style["font"] = self.font_box.currentFont().family()
        self._style_changed()
        self.edit.setFocus()

    def _set_align(self, key):
        for k, b in self.align_btns.items():
            b.setChecked(k == key)
        self.style["align"] = key
        self._style_changed()
        self.edit.setFocus()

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
        if hasattr(self, "dir_box"):
            self.style["dir"] = self.dir_box.currentData()
            self.style["digits"] = self.digits.currentData()
        c = _rgb(self.style["color"])
        self.color_btn.setStyleSheet(f"background:{c.name()}; border:1px solid #888; border-radius:4px;")
        z = self.viewer.zoom
        fam = self.style.get("font") or self.style.get("font_display") or QT_FAMILY.get(self.style.get("family"), "Arial")
        f = QFont(fam)
        f.setPixelSize(max(6, int(round(self.style["size"] * z))))
        f.setBold(self.style["bold"])
        f.setItalic(self.style["italic"])
        self.edit.setFont(f)
        fill = _rgb(self.fill)
        self.edit.setStyleSheet(f"QPlainTextEdit {{ background: {fill.name()}; color: {c.name()}; "
                                f"selection-background-color: #3390FF; selection-color: white; }}")
        if hasattr(self, "edit"):
            self._changed()
        self.reposition()

    def _changed(self):
        from util import convert_digits
        t = self.edit.toPlainText()
        t2 = convert_digits(t, self.style.get("digits", "auto"))
        if t2 != t:            # show the chosen digits while typing (same length, so the cursor stays)
            cur = self.edit.textCursor()
            pos = cur.position()
            self.edit.blockSignals(True)
            self.edit.setPlainText(t2)
            self.edit.blockSignals(False)
            cur = self.edit.textCursor()
            cur.setPosition(min(pos, len(t2)))
            self.edit.setTextCursor(cur)
            t = t2
        d = self.style.get("dir", "auto")
        rtl = is_rtl(t) if d == "auto" else d == "rtl"
        opt = self.edit.document().defaultTextOption()
        opt.setTextDirection(Qt.RightToLeft if rtl else Qt.LeftToRight)
        al = self.style.get("align", "auto")
        qal = {"left": Qt.AlignLeft, "center": Qt.AlignHCenter, "right": Qt.AlignRight, "justify": Qt.AlignJustify}
        opt.setAlignment(qal.get(al, Qt.AlignRight if rtl else Qt.AlignLeft) | Qt.AlignAbsolute)
        self.edit.document().setDefaultTextOption(opt)
        self._fit_height()

    def _fit_height(self):
        z = self.viewer.zoom
        self.edit.document().setTextWidth(self.edit.viewport().width())
        # a plain-text document measures its height in lines (wrapped lines included)
        lines = max(1.0, self.edit.document().size().height())
        h = lines * self.edit.fontMetrics().lineSpacing() + 4
        min_h = self.pt.height() * z if self.mode == "edit" else self.style["size"] * 1.5 * z
        self.edit.setFixedHeight(int(max(min_h, h + 4)))
        self.setFixedSize(self.width(), self.BAR_H + self.edit.height())
        self.grip.setGeometry(self.pad.width() + self.edit.width() - 7, self.BAR_H, 7, self.edit.height())
        self.grip.raise_()

    # ---- position ----
    def move_to(self, x, y):
        pw, ph = self.viewer.page_sizes[self.idx]
        self.pt.moveTo(max(0.0, min(x, pw - 20)), max(0.0, min(y, ph - 10)))
        self.moved = True
        self.reposition()

    def set_width(self, w_pt):
        pw = self.viewer.page_sizes[self.idx][0]
        self.pt.setWidth(max(40.0, min(w_pt, pw - self.pt.x())))
        self.moved = True
        self.reposition()

    def reposition(self):
        """Place the box on the page according to the zoom."""
        z = self.viewer.zoom
        page = self.viewer.pages[self.idx]
        edit_w = max(60, int(self.pt.width() * z))
        ex = int(self.pt.x() * z)                       # where the text box must be
        w = max(edit_w, self.BAR_W)
        x = max(0, min(ex, page.width() - w))
        off = max(0, ex - x)
        w = max(w, off + edit_w)
        y = max(0, int(self.pt.y() * z) - self.BAR_H)
        self.edit.setFixedWidth(edit_w)
        self.pad.setFixedWidth(off)
        self.hpad.setFixedWidth(off)
        self.setFixedWidth(w)
        self.move(x, y)
        self._fit_height()
        self.raise_()

    # ---- result ----
    def geometry_pt(self):
        z = self.viewer.zoom
        g = self.edit.mapTo(self.viewer.pages[self.idx], self.edit.rect().topLeft())
        return QRectF(g.x() / z, g.y() / z, self.edit.width() / z, self.edit.height() / z)

    def apply(self):
        from util import convert_digits
        text = convert_digits(self.edit.toPlainText(), self.style.get("digits", "auto"))
        self.viewer.inline_apply(self, text, dict(self.style), self.geometry_pt())


class NotePopup(QFrame):
    """Write / change a note right on the page – no dialog. Ctrl+Enter or ✓ saves, Esc closes."""

    def __init__(self, viewer, idx, anchor_view, text="", xref=None, title="Note"):
        super().__init__(viewer.pages[idx])
        self.viewer, self.idx, self.xref, self.anchor = viewer, idx, xref, anchor_view
        self.orig = text
        self.setObjectName("notePopup")
        self.setStyleSheet("QFrame#notePopup { background: #FFF8C4; border: 1px solid #C9B44A; border-radius: 6px; }"
                           "QPlainTextEdit { background: #FFFDE8; border: none; color: #222; }"
                           "QToolButton { border: none; padding: 2px 6px; color: #333; }"
                           "QToolButton:hover { background: #F2E48A; border-radius: 4px; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 6)
        lay.setSpacing(2)
        top = QHBoxLayout()
        lab = QLabel(title)
        lab.setStyleSheet("font-weight:600; color:#6B5A00;")
        top.addWidget(lab)
        top.addStretch()
        for text_, tip, fn in (("✓", "Save (Ctrl+Enter)", lambda: viewer.close_note(True)),
                               ("🗑", "Delete this note", self._delete),
                               ("✕", "Close without saving (Esc)", lambda: viewer.close_note(False))):
            b = QToolButton()
            b.setText(text_)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            if text_ == "🗑" and xref is None:
                b.hide()
            top.addWidget(b)
        lay.addLayout(top)
        self.edit = QPlainTextEdit(text)
        self.edit.setMinimumSize(230, 90)
        lay.addWidget(self.edit)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=lambda: viewer.close_note(True))
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=lambda: viewer.close_note(True))
        QShortcut(QKeySequence("Escape"), self, activated=lambda: viewer.close_note(False))
        self.edit.textChanged.connect(self._dir)
        self._dir()
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self.edit.setFocus()
        from PySide6.QtGui import QTextCursor
        self.edit.moveCursor(QTextCursor.End)

    def _dir(self):
        rtl = is_rtl(self.edit.toPlainText())
        opt = self.edit.document().defaultTextOption()
        opt.setTextDirection(Qt.RightToLeft if rtl else Qt.LeftToRight)
        opt.setAlignment((Qt.AlignRight if rtl else Qt.AlignLeft) | Qt.AlignAbsolute)
        self.edit.document().setDefaultTextOption(opt)

    def reposition(self):
        z = self.viewer.zoom
        page = self.viewer.pages[self.idx]
        r = self.anchor
        x = int(r.x1 * z) + 6
        y = int(r.y0 * z)
        if x + self.width() > page.width():
            x = max(0, int(r.x0 * z) - self.width() - 6)
        y = max(0, min(y, page.height() - self.height()))
        self.move(x, y)

    def _delete(self):
        v = self.viewer
        v.note_popup = None
        self.hide()
        self.deleteLater()
        if self.xref is not None:
            v.delete_annot(self.idx, self.xref)

    def text(self):
        return self.edit.toPlainText().strip()
