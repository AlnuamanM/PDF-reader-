"""D&A brand: colours (taken from the logo), assets and the application style sheet."""
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette, QPixmap

# logo red = (136, 15, 18) = #880F12, logo ink = near black
LIGHT = dict(chrome="#F7F3F3", border="#E2D5D5", ink="#1B1717", muted="#9A8E8E", hover="#F1DEDE",
             viewer="#D8D4D4", accent="#880F12", accent_text="#FFFFFF", field="#FFFFFF",
             panel="#FFFFFF", select=(136, 15, 18, 70), mark="mark.png", logo="logo.png")
DARK = dict(chrome="#1F1B1B", border="#3A3232", ink="#F0EBEB", muted="#8F8585", hover="#3A2A2B",
            viewer="#2A2626", accent="#E0545A", accent_text="#1A1111", field="#2A2626",
            panel="#252121", select=(224, 84, 90, 95), mark="mark_dark.png", logo="logo_dark.png")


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
QStatusBar QLabel {{ color: {t['muted']}; padding: 0 8px; }}
QToolBar {{ background: {t['chrome']}; border: none; spacing: 0; padding: 0; }}
QToolBar QLabel {{ color: {t['ink']}; }}
QLabel#brandText {{ color: {t['accent']}; font-weight: 600; font-size: 13px; padding: 0 8px 0 6px; }}

/* ---------- ribbon ---------- */
QTabWidget#ribbon::pane {{ border: none; border-top: 1px solid {t['border']};
                          border-bottom: 1px solid {t['border']}; background: {t['chrome']}; }}
QTabWidget#ribbon > QTabBar::tab {{ background: transparent; color: {t['ink']}; padding: 7px 16px;
                                   border: none; border-bottom: 2px solid transparent; margin: 0; }}
QTabWidget#ribbon > QTabBar::tab:hover {{ background: {t['hover']}; }}
QTabWidget#ribbon > QTabBar::tab:selected {{ color: {t['accent']}; font-weight: 600;
                                            border-bottom: 2px solid {t['accent']}; }}
QTabWidget#ribbon > QTabBar::tab:first {{ background: {t['accent']}; color: {t['accent_text']};
                                         font-weight: 600; }}
QTabWidget#ribbon > QTabBar::tab:first:hover {{ background: {t['accent']}; }}
QFrame#ribbonGroup {{ border: none; border-right: 1px solid {t['border']}; }}
QLabel#groupLabel {{ color: {t['muted']}; font-size: 11px; padding: 0 0 2px 0; }}
QToolButton#big {{ padding: 4px 4px 2px 4px; min-width: 64px; }}
QToolButton#small {{ padding: 2px 6px; text-align: left; }}

/* ---------- document tabs ---------- */
QTabBar#docTabs {{ background: {t['chrome']}; }}
QTabBar#docTabs::tab {{ background: {t['chrome']}; color: {t['muted']}; padding: 6px 12px;
                       border: 1px solid transparent; border-bottom: none; margin-right: 2px;
                       border-top-left-radius: 6px; border-top-right-radius: 6px; min-width: 90px; }}
QTabBar#docTabs::tab:selected {{ background: {t['panel']}; color: {t['ink']}; font-weight: 600;
                                border-color: {t['border']}; border-top: 2px solid {t['accent']}; }}
QTabBar#docTabs::tab:hover:!selected {{ background: {t['hover']}; color: {t['ink']}; }}

/* ---------- buttons, fields ---------- */
QToolButton {{ color: {t['ink']}; background: transparent; border: 1px solid transparent;
              border-radius: 5px; padding: 4px 6px; }}
QToolButton:hover {{ background: {t['hover']}; border-color: {t['border']}; }}
QToolButton:pressed, QToolButton:checked {{ background: {t['accent']}; color: {t['accent_text']}; }}
QToolButton:disabled {{ color: {t['muted']}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QLineEdit, QPlainTextEdit, QComboBox {{ background: {t['field']}; color: {t['ink']};
                            border: 1px solid {t['border']}; border-radius: 4px; padding: 3px 6px;
                            selection-background-color: {t['accent']}; selection-color: {t['accent_text']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border: 1px solid {t['accent']}; }}
QComboBox QAbstractItemView {{ background: {t['field']}; color: {t['ink']};
                              selection-background-color: {t['accent']}; selection-color: {t['accent_text']}; }}
QPushButton {{ background: {t['field']}; color: {t['ink']}; border: 1px solid {t['border']};
              border-radius: 5px; padding: 5px 14px; }}
QPushButton:hover {{ border-color: {t['accent']}; color: {t['accent']}; }}
QPushButton:pressed {{ background: {t['accent']}; color: {t['accent_text']}; }}
QPushButton:disabled {{ color: {t['muted']}; }}
QPushButton#primary {{ background: {t['accent']}; color: {t['accent_text']}; border-color: {t['accent']}; }}
QPushButton#primary:hover {{ color: {t['accent_text']}; }}
QCheckBox, QRadioButton {{ color: {t['ink']}; }}
QGroupBox {{ color: {t['ink']}; border: 1px solid {t['border']}; border-radius: 6px; margin-top: 10px; padding-top: 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; }}
QDialog, QMessageBox, QProgressDialog, QInputDialog {{ background: {t['chrome']}; color: {t['ink']}; }}
QDialog QLabel, QMessageBox QLabel, QProgressDialog QLabel {{ color: {t['ink']}; }}

/* ---------- lists, trees, docks ---------- */
QListWidget, QTreeWidget, QTableWidget {{ background: {t['panel']}; color: {t['ink']};
                                         border: 1px solid {t['border']}; outline: none; }}
QListWidget::item, QTreeWidget::item {{ padding: 3px; border-radius: 4px; }}
QListWidget::item:hover, QTreeWidget::item:hover {{ background: {t['hover']}; }}
QListWidget::item:selected, QTreeWidget::item:selected {{ background: {t['accent']}; color: {t['accent_text']}; }}
QHeaderView::section {{ background: {t['chrome']}; color: {t['muted']}; border: none;
                       border-bottom: 1px solid {t['border']}; padding: 4px; }}
QDockWidget {{ color: {t['ink']}; }}
QDockWidget::title {{ background: {t['chrome']}; padding: 6px 8px; border-bottom: 1px solid {t['border']};
                     font-weight: 600; }}
QTabWidget#side::pane {{ border: none; border-top: 1px solid {t['border']}; background: {t['panel']}; }}
QTabWidget#side > QTabBar::tab {{ background: transparent; color: {t['muted']}; padding: 6px 10px; border: none;
                                 border-bottom: 2px solid transparent; }}
QTabWidget#side > QTabBar::tab:selected {{ color: {t['accent']}; border-bottom: 2px solid {t['accent']}; font-weight: 600; }}
QTabWidget#side > QTabBar::tab:hover {{ color: {t['ink']}; }}
QSplitter::handle {{ background: {t['border']}; }}

/* ---------- menus, tooltips, scrollbars ---------- */
QMenu {{ background: {t['chrome']}; color: {t['ink']}; border: 1px solid {t['border']}; padding: 4px; }}
QMenu::item {{ padding: 5px 22px 5px 12px; border-radius: 4px; }}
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
