"""A small ribbon: tabs that hold groups of big and small buttons."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QScrollArea, QTabWidget, QToolButton, QVBoxLayout, QWidget)


def _button(action, big):
    b = QToolButton()
    b.setDefaultAction(action)
    b.setAutoRaise(True)
    if big:
        b.setObjectName("big")
        b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        b.setIconSize(QSize(30, 30))
    else:
        b.setObjectName("small")
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        b.setIconSize(QSize(18, 18))
    if action.menu():
        b.setPopupMode(QToolButton.InstantPopup)
    return b


class RibbonTab(QWidget):
    def __init__(self):
        super().__init__()
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(6, 4, 6, 2)
        self.lay.setSpacing(0)
        self.lay.addStretch()

    def group(self, title, *items):
        """items: QAction -> big button; tuple/list -> a column of small buttons/widgets; QWidget -> as is."""
        fr = QFrame()
        fr.setObjectName("ribbonGroup")
        outer = QVBoxLayout(fr)
        outer.setContentsMargins(8, 0, 8, 0)
        outer.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(2)
        row.setAlignment(Qt.AlignTop)
        for it in items:
            if isinstance(it, QAction):
                row.addWidget(_button(it, True), 0, Qt.AlignTop)
            elif isinstance(it, (tuple, list)):
                col = QVBoxLayout()
                col.setSpacing(0)
                col.setAlignment(Qt.AlignTop)
                for x in it:
                    col.addWidget(_button(x, False) if isinstance(x, QAction) else x)
                row.addLayout(col)
            else:
                row.addWidget(it, 0, Qt.AlignTop)
        outer.addLayout(row)
        outer.addStretch()
        lab = QLabel(title)
        lab.setObjectName("groupLabel")
        lab.setAlignment(Qt.AlignCenter)
        outer.addWidget(lab)
        self.lay.insertWidget(self.lay.count() - 1, fr)
        return fr


class Ribbon(QTabWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("ribbon")
        self.setDocumentMode(True)
        self.setFixedHeight(156)

    def add(self, name):
        t = RibbonTab()
        sa = QScrollArea()
        sa.setWidget(t)
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.addTab(sa, name)
        return t
