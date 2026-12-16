"""D&A PDF reader – main window: ribbon, document tabs, home page and side panels."""
import os
import sys
import tempfile
from pathlib import Path

import pymupdf
from PySide6.QtCore import QPointF, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QKeySequence
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QGridLayout, QPushButton, QDialog, QDialogButtonBox, QDockWidget, QFileDialog,
                               QHBoxLayout, QInputDialog, QLabel, QMainWindow, QMenu, QMessageBox,
                               QProgressDialog, QSpinBox, QStackedWidget, QTabBar, QTabWidget, QToolButton,
                               QVBoxLayout, QWidget)

import dialogs
import engineering as eng
from brand import DARK, LIGHT, asset, make_palette, make_stylesheet
from home import HomePage
from icons import make_icon
from panels import (BookmarkPanel, HistoryPanel, LayerPanel, MarkupsPanel, SearchPanel, ThumbPanel)
from ribbon import Ribbon
from i18n import tr
from util import APP_NAME, CREDITS, WHATS_NEW, Store, parse_pages, prune_thumbs
from viewer import Viewer

TOOLS = ["select", "objects", "hand", "note", "text", "pen", "pen_hl", "line", "arrow", "rect", "cloud", "ellipse", "count", "print_area",
         "len", "area", "calib"]


class MainWindow(QMainWindow):
    def __init__(self, store):
        super().__init__()
        self.store = store
        self.dark = bool(store.get("dark", False))
        self.opts = {"color": tuple(store.get("color", (0.80, 0.07, 0.10))), "width": float(store.get("width", 2.0)),
                     "hl_color": (1.0, 0.92, 0.2), "snap": bool(store.get("snap", True)),
                     "text_size": float(store.get("text_size", 12)), "text_color": tuple(store.get("text_color", (0, 0, 0))),
                     "text_bold": bool(store.get("text_bold", False)), "text_italic": bool(store.get("text_italic", False)),
                     "stamp_w": float(store.get("stamp_w", 40)), "stamp_angle": float(store.get("stamp_angle", 0)),
                     "stamp_jitter": float(store.get("stamp_jitter", 6)), "stamp_repeat": bool(store.get("stamp_repeat", True)),
                     "count_group": store.get("count_group", "Item"), "dash": store.get("dash", "solid"),
                     "start": int(store.get("start", 0)), "end": int(store.get("end", 0)),
                     "fill_on": bool(store.get("fill_on", False)), "fill": tuple(store.get("fill", (1.0, 0.9, 0.6))),
                     "opacity": float(store.get("opacity", 1.0)), "count_styles": dict(store.get("count_styles", {}))}
        self.A = {}
        self.icon_actions = []
        self.threads = []
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(asset("app.png")))
        self.setAcceptDrops(True)
        self.resize(1360, 860)

        # ---- central area: ribbon, document tabs, pages ----
        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.ribbon = Ribbon()
        lay.addWidget(self.ribbon)
        self.text_host = QWidget()          # the text formatting bar appears here while text is being typed
        tl = QVBoxLayout(self.text_host)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(0)
        self.text_host.hide()
        lay.addWidget(self.text_host)
        self.tabs = QTabBar()
        self.tabs.setObjectName("docTabs")
        self.tabs.setTabsClosable(True)
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        lay.addWidget(self.tabs)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.home = HomePage(store)
        self.home.openRequested.connect(self.open_path)
        self.home.openDialogRequested.connect(self.open_dialog)
        self.stack.addWidget(self.home)
        self.tabs.addTab("Home")
        self.tabs.setTabButton(0, QTabBar.RightSide, None)

        # ---- panels ----
        self.thumbs, self.bookmarks, self.layers = ThumbPanel(), BookmarkPanel(), LayerPanel()
        self.search, self.history, self.markups = SearchPanel(), HistoryPanel(), MarkupsPanel()
        self.left = self._dock("Navigation", Qt.LeftDockWidgetArea,
                               [(self.thumbs, "Pages"), (self.bookmarks, "Bookmarks"), (self.layers, "Layers")], 200)
        self.right = self._dock("Tools", Qt.RightDockWidgetArea,
                                [(self.search, "Find"), (self.history, "Changes"), (self.markups, "Markups")], 260)
        self.right.hide()
        self.resizeDocks([self.left], [220], Qt.Horizontal)
        self.all_panels = [self.thumbs, self.bookmarks, self.layers, self.search, self.history, self.markups]

        # ---- status bar ----
        sb = self.statusBar()
        self.lbl_scale = QLabel("")
        self.zoom_box = QComboBox()
        self.zoom_box.setEditable(True)
        self.zoom_box.addItems(["25%", "50%", "75%", "100%", "125%", "150%", "200%", "400%", "800%"])
        self.zoom_box.setFixedWidth(88)
        self.zoom_box.lineEdit().returnPressed.connect(self._zoom_typed)
        self.zoom_box.activated.connect(lambda *_: self._zoom_typed())
        sb.addPermanentWidget(self.lbl_scale)
        sb.addPermanentWidget(self.zoom_box)
        self.lbl_version = QLabel(f"v{CREDITS['version']}")
        self.lbl_version.setToolTip("Program version – File → Check for updates")
        sb.addPermanentWidget(self.lbl_version)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.timeout.connect(self.refresh_panels)

        import updater
        self.updater = updater.Updater(self, store)
        lay.insertWidget(lay.indexOf(self.text_host), self.updater.bar)
        self.statusBar().addPermanentWidget(self.updater.badge)
        self._build_actions()
        self._build_ribbon()
        self.apply_theme()
        self.tabs.setCurrentIndex(0)
        self._tab_changed(0)
        self.update_actions()

    # ------------------------------------------------------------------
    # building blocks
    # ------------------------------------------------------------------
    def _dock(self, title, area, panels, width):
        dock = QDockWidget(title, self)
        dock.setFeatures(QDockWidget.DockWidgetClosable | QDockWidget.DockWidgetMovable)
        tw = QTabWidget()
        tw.setObjectName("side")
        for p, name in panels:
            tw.addTab(p, name)
        dock.setWidget(tw)
        dock.setMinimumWidth(width)
        dock.tw = tw
        self.addDockWidget(area, dock)
        return dock

    def act(self, name, text, icon=None, slot=None, key=None, checkable=False, tip=None):
        text, tip = tr(text), tr(tip or text.replace("&", ""))
        a = QAction(text, self)
        if key:
            a.setShortcut(QKeySequence(key))
        a.setCheckable(checkable)
        a.setToolTip(tip)
        if slot:
            a.triggered.connect(lambda *_, s=slot: self._run(s))
        if icon:
            self.icon_actions.append((a, icon))
        self.A[name] = a
        return a

    def _run(self, slot):
        try:
            slot()
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, APP_NAME, f"Sorry, that did not work:\n{ex}")

    def need(self):
        v = self.cur()
        if v is None:
            self.statusBar().showMessage("Open a PDF first.", 3000)
        return v

    def cur(self):
        w = self.stack.currentWidget()
        return w if isinstance(w, Viewer) else None

    def viewers(self):
        return [self.stack.widget(i) for i in range(1, self.stack.count())]

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def _build_actions(self):
        a = self.act
        # file
        a("open", "Open", "open", self.open_dialog, "Ctrl+O")
        a("recent", "Recent", "recent")
        self.recent_menu = QMenu(self)
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        self.A["recent"].setMenu(self.recent_menu)
        a("home", "Home page", "home", lambda: self.tabs.setCurrentIndex(0))
        a("save", "Save", "save", self.save, "Ctrl+S")
        a("saveas", "Save as…", "saveas", self.save_as, "Ctrl+Shift+S")
        a("savecopy", "Save a copy…", "saveas", lambda: self.save_as(copy=True))
        a("print", "Print…", "print", self.print_doc, "Ctrl+P", tip="Print with preview and all options (Ctrl+P)")
        a("print_page", "Current page", "print_page", lambda: self.print_doc({"range": "current"}))
        a("print_view", "What's on screen", "print_view", lambda: self.print_doc({"range": "view"}),
          tip="Print exactly the part of the page you see now")
        a("print_scale", "To scale", "to_scale", lambda: self.print_doc({"scale": "toscale"}),
          tip="Print the drawing at a chosen scale, e.g. an A1 1:100 drawing on A3 at 1:200")
        a("print_poster", "Poster / tiles", "poster", lambda: self.print_doc({"poster": True, "scale": "actual"}),
          tip="Print a big drawing at full size over several smaller sheets")
        a("print_nup", "Pages per sheet", "thumbs", lambda: self.print_doc({"nup": 4}))
        a("print_pdf", "Print to PDF", "saveas", lambda: self.print_doc({}, to_pdf=True),
          tip="Save the print layout as a PDF (for print shops and plotters)")
        a("compare", "Compare drawings", "compare", self.compare,
          tip="Overlay two versions of a drawing: red = added, blue = removed")
        a("word", "To Word", "word", self.to_word)
        a("images", "To images", "images", self.to_images)
        a("text_extract", "To text", "text_extract", self.to_text)
        a("props", "Properties", "props", self.properties)
        a("about", "About", "props", self.about)
        a("update", "Check for updates", "refresh", lambda: self.updater.check(silent=False))
        a("shortcuts", "Shortcuts", "props", self.show_shortcuts, "F1", tip="Keyboard shortcuts (F1)")
        a("images_pdf", "Images to PDF", "images_pdf", self.images_to_pdf,
          tip="Make a PDF from photos or scans: order them, choose how many per page")
        a("table", "Table", "table", self.insert_table, tip="Insert a table: write it, then drag a box on the page")
        a("count_legend", "Count table", "table", self.count_legend, tip="Insert a table with every counted item, its symbol and number")
        a("obj_size", "Size…", "fit_page", lambda: self.obj_cmd("size"), tip="Exact size, position and angle (double-click also works)")
        a("obj_rot_l", "Turn left", "rotate_l", lambda: self.obj_cmd("rot", -90))
        a("obj_rot_r", "Turn right", "rotate_r", lambda: self.obj_cmd("rot", 90))
        a("obj_flip", "Mirror", "compare", lambda: self.obj_cmd("flip"))
        a("obj_front", "To front", "move_up", lambda: self.obj_cmd("front"), tip="Draw it on top of everything")
        a("obj_opacity", "Opacity", "night", tip="Make the picture see-through")
        om = QMenu(self)
        for v_ in (100, 75, 50, 25):
            om.addAction(f"{v_} %", lambda *_, x=v_: self.obj_cmd("opacity", x / 100))
        self.A["obj_opacity"].setMenu(om)
        a("obj_edit", "Edit table", "table", lambda: self.obj_cmd("edit"), tip="Change the text, rows, columns of the selected table")
        a("obj_delete", "Delete", "trash", lambda: self.obj_cmd("delete"), tip="Delete the selected objects (Delete key)")
        a("language", "Language", "lang", tip="English / العربية")
        lm = QMenu(self)
        for code, label in (("en", "English"), ("ar", "العربية")):
            x = lm.addAction(label, lambda *_, c=code: self.set_language(c))
            x.setCheckable(True)
            x.setChecked(self.store.get("lang", "en") == code)
        self.A["language"].setMenu(lm)
        a("translate", "Translate to Arabic", "text_extract", self.translate_sel, None, tip="Translate the selected text (English ⇄ Arabic)")
        a("split", "Split", "split", self.split)
        a("merge", "Merge files", "merge", self.merge)
        a("close", "Close file", "close", lambda: self._close_tab(self.tabs.currentIndex()), "Ctrl+W")
        a("exit", "Exit", "exit", self.close)
        # edit
        a("undo", "Undo", "undo", lambda: self.cur() and self.cur().undo_step(), "Ctrl+Z")
        a("redo", "Redo", "redo", lambda: self.cur() and self.cur().redo_step(), "Ctrl+Y")
        a("find", "Find", "find", self.focus_find, "Ctrl+F")
        a("copy", "Copy", "copy", self.copy_text)
        a("edit_text", "Edit text", "edit_text", self.edit_text, None, tip="Click on any text to change it right there (or select text first)")
        a("add_text", "Add text", "add_text", lambda: self.tool("text"), None, tip="Click on the page to type new text")
        self.A["add_text"].setCheckable(True)
        a("delete_text", "Delete text", "erase", self.delete_text, None, tip="Remove the selected text")
        a("redact", "Redact", "redact", self.redact, None, tip="Cover the selected text for good – in black or white")
        a("insert_image", "Picture", "image", self.add_image, tip="Insert a picture (photo, logo, drawing). Then move / resize it freely")
        a("paste_image", "Paste picture", "paste_image", self.paste_picture, "Ctrl+V",
          tip="Put a copied picture on the page (screenshot, from Word, AutoCAD, a file…) – Ctrl+V")
        # annotate
        a("highlight", "Highlight", "highlight", lambda: self.annotate("highlight"))
        a("underline", "Underline", "underline", lambda: self.annotate("underline"))
        a("strike", "Strike", "strike", lambda: self.annotate("strikeout"))
        a("hlnote", "Highlight + note", "hlnote", self.highlight_note)
        for n, t, i in (("select", "Select", "select"), ("objects", "Select objects", "objects"), ("hand", "Hand", "hand"), ("note", "Note", "note"),
                        ("pen", "Pen", "pen"), ("pen_hl", "Highlighter", "pen_hl"), ("line", "Line", "line"),
                        ("arrow", "Arrow", "arrow"), ("rect", "Rectangle", "rect"), ("ellipse", "Ellipse", "ellipse"),
                        ("cloud", "Revision cloud", "cloud"),
                        ("len", "Length", "measure"), ("area", "Area", "area"), ("calib", "Calibrate", "calibrate"),
                        ("count", "Count", "count"), ("print_area", "Print area", "print_area")):
            x = a("t_" + n, t, i, lambda n=n: self.tool(n), None, True)
        self.A["t_text"] = self.A["add_text"]
        self.tool_group = QActionGroup(self)
        self.tool_group.setExclusive(True)
        for n in TOOLS:
            self.tool_group.addAction(self.A["t_" + n])
        self.A["t_select"].setChecked(True)
        # pages
        a("del_pages", "Delete pages", "delete_pages", self.del_pages)
        a("ins_blank", "Blank page", "insert_blank", self.ins_blank)
        a("ins_pdf", "From PDF…", "insert_pdf", self.ins_pdf)
        a("rot_l", "Rotate L", "rotate_l", lambda: self.rotate_pages(-90))
        a("rot_r", "Rotate R", "rotate_r", lambda: self.rotate_pages(90))
        a("extract", "Extract pages", "extract", self.extract)
        a("up", "Move up", "move_up", lambda: self.move_page(-1))
        a("down", "Move down", "move_down", lambda: self.move_page(1))
        # sign & stamp
        a("signature", "Signature / stamp", "signature", self.stamp_library)
        a("date_stamp", "Date stamp", "date", self.date_stamp)
        a("review", "Review stamp", "review", tip="Approved / revise / rejected – with today's date and your name")
        rm = QMenu(self)
        for key, en, ar_, col in dialogs.REVIEW_STAMPS:
            rm.addAction(f"{en} – {ar_}", lambda *_, k=key: self.review_stamp(k))
        rm.addSeparator()
        rm.addAction(tr("Reviewer name…"), lambda: self.reviewer_name(ask=True))
        self.A["review"].setMenu(rm)
        a("to_dxf", "PDF to AutoCAD", "dxf", self.to_dxf, tip="Lines, text and layers as an AutoCAD drawing (DXF), "
                                                              "at real size when the page has a scale")
        a("takeoff", "Export to Excel", "xlsx", self.export_takeoff,
          tip="Measurements, counts and comments as an Excel workbook (quantities)")
        # measure
        a("ratio", "Set scale", "ratio_icon" if False else "measure", self.set_ratio)
        a("markups_csv", "Export CSV", "csv", self.markups.export_csv)
        a("snap", "Snap to lines", "snap", self.toggle_snap, None, True)
        self.A["snap"].setChecked(self.opts["snap"])
        # view
        a("zoom_in", "Zoom in", "zoom_in", lambda: self.zoom_by(1.25), "Ctrl+=")
        a("zoom_out", "Zoom out", "zoom_out", lambda: self.zoom_by(0.8), "Ctrl+-")
        a("fit_width", "Fit width", "fit_width", lambda: self.need() and self.cur().fit_width(), "Ctrl+0")
        a("fit_page", "Fit page", "fit_page", lambda: self.need() and self.cur().fit_page(), "Ctrl+9")
        a("actual", "Actual size", "actual", lambda: self.need() and self.cur().set_zoom(96 / 72), "Ctrl+1")
        a("view_l", "Rotate view left", "rotate_l", lambda: self.rotate_view(-90))
        a("view_r", "Rotate view right", "rotate_r", lambda: self.rotate_view(90))
        a("night", "Invert page colours", "night", self.toggle_night, None, True)
        a("dark", "Dark theme", "night", self.toggle_dark, None, True)
        self.A["night"].setChecked(bool(self.store.get("night", False)))
        self.A["dark"].setChecked(self.dark)
        a("fullscreen", "Full screen", "fullscreen", self.toggle_fullscreen, "F11")
        a("first", "First", "first", lambda: self.need() and self.cur().goto_page(0))
        a("prev", "Previous", "prev", lambda: self.need() and self.cur().goto_page(self.cur().current_page() - 1))
        a("next", "Next", "next", lambda: self.need() and self.cur().goto_page(self.cur().current_page() + 1))
        a("last", "Last", "last", lambda: self.need() and self.cur().goto_page(10 ** 6))
        a("show_nav", "Pages panel", "thumbs", lambda: self.show_panel(self.left, self.thumbs))
        a("show_bm", "Bookmarks", "bookmark", lambda: self.show_panel(self.left, self.bookmarks))
        a("show_layers", "Layers", "layers", lambda: self.show_panel(self.left, self.layers))
        a("show_hist", "Changes", "history", lambda: self.show_panel(self.right, self.history))
        a("show_mk", "Markups", "markups", lambda: self.show_panel(self.right, self.markups))
        for n in ("t_select",):
            pass
        self.zoom_actions_need = ["zoom_in", "zoom_out", "fit_width", "fit_page", "actual"]

        self.needs_doc = ["save", "saveas", "savecopy", "print", "word", "images", "text_extract", "props", "split",
                          "close", "find", "add_text", "edit_text", "insert_image", "del_pages", "ins_blank", "ins_pdf", "rot_l",
                          "rot_r", "extract", "up", "down", "signature", "date_stamp", "ratio", "markups_csv", "snap",
                          "zoom_in", "zoom_out", "fit_width", "fit_page", "actual", "view_l", "view_r", "night",
                          "first", "prev", "next", "last", "show_nav", "show_bm", "show_layers", "show_hist",
                          "show_mk", "table", "count_legend", "obj_size", "obj_rot_l", "obj_rot_r", "obj_flip", "obj_front",
                          "obj_opacity", "obj_edit", "obj_delete", "print_page", "print_view", "print_scale", "print_poster", "print_nup", "print_pdf",
                          "compare"] + ["t_" + t for t in TOOLS]
        self.needs_sel = ["delete_text", "redact", "highlight", "underline", "strike", "hlnote", "copy", "translate"]

    # ------------------------------------------------------------------
    # ribbon
    # ------------------------------------------------------------------
    def _build_ribbon(self):
        """Tabs follow the job: File → Home (everyday) → Edit (text & objects) → Insert → Annotate → Pages →
        Measure → View. Main command = big button, related ones = small buttons beside it."""
        A = self.A
        r = self.ribbon
        t = r.add("File")
        t.group("Open", A["open"], (A["recent"], A["home"]))
        t.group("Save", A["save"], (A["saveas"], A["savecopy"]))
        t.group("Print", A["print"], (A["print_page"], A["print_view"], A["t_print_area"]),
                (A["print_scale"], A["print_poster"], A["print_nup"]))
        t.group("Export", A["to_dxf"], (A["word"], A["images"], A["text_extract"]), (A["print_pdf"], A["takeoff"]))
        t.group("Convert", A["images_pdf"], (A["split"], A["merge"]))
        t.group("Info", (A["props"], A["shortcuts"], A["about"]), (A["update"], A["close"], A["exit"]))

        t = r.add("Home")
        t.group("Undo", (A["undo"], A["redo"], A["copy"]))
        t.group("Select", A["t_select"], A["t_objects"], A["t_hand"])
        t.group("Find", A["find"])
        t.group("Quick tools", A["add_text"], A["edit_text"], A["highlight"], A["signature"])
        t.group("Zoom", (A["zoom_in"], A["zoom_out"]), (A["fit_width"], A["fit_page"]))
        t.group("Navigate", (A["first"], A["prev"]), self._page_spin_widget(), (A["next"], A["last"]))
        t.group("Print", A["print"])

        t = r.add("Edit")
        t.group("Text", A["edit_text"], A["add_text"], (A["delete_text"], A["redact"], A["copy"]))
        t.group("Objects", A["t_objects"], (A["obj_size"], A["obj_rot_l"], A["obj_rot_r"]),
                (A["obj_flip"], A["obj_front"], A["obj_opacity"]), (A["obj_edit"], A["obj_delete"]))
        t.group("Translate", A["translate"])
        t.group("History", A["show_hist"], (A["undo"], A["redo"]))

        t = r.add("Insert")
        t.group("Insert", A["insert_image"], A["paste_image"], A["table"], A["t_note"], (A["ins_blank"], A["ins_pdf"]))
        t.group("Sign & stamp", A["signature"], (A["date_stamp"],))
        t.group("Stamp settings", self._stamp_widget())

        t = r.add("Annotate")
        t.group("Text markup", A["highlight"], (A["underline"], A["strike"], A["hlnote"]))
        t.group("Draw", A["t_pen"], A["t_pen_hl"], (A["t_line"], A["t_arrow"]), (A["t_rect"], A["t_ellipse"]))
        t.group("Line style", self._style_widget())
        t.group("Review", A["t_cloud"], A["review"])
        t.group("Comments", A["t_note"], (A["show_mk"], A["t_objects"], A["takeoff"]))

        t = r.add("Pages")
        t.group("Organise", A["del_pages"], A["extract"], (A["ins_blank"], A["ins_pdf"]))
        t.group("Rotate", (A["rot_l"], A["rot_r"]))
        t.group("Order", (A["up"], A["down"]))
        t.group("Split / merge", A["split"], A["merge"])
        t.group("Convert", A["images_pdf"])

        t = r.add("Measure")
        t.group("Scale", A["t_calib"], A["ratio"], self._scale_widget())
        t.group("Measure", A["t_len"], A["t_area"], (A["snap"],))
        t.group("Count", A["t_count"], self._count_widget(), (A["count_legend"],))
        t.group("Results", A["show_mk"], A["takeoff"], (A["markups_csv"],))
        t.group("Revisions", A["compare"])

        t = r.add("View")
        t.group("Zoom", (A["zoom_in"], A["zoom_out"]), (A["fit_width"], A["fit_page"], A["actual"]))
        t.group("Rotate view", (A["view_l"], A["view_r"]))
        t.group("Appearance", A["night"], A["dark"], A["fullscreen"])
        t.group("Panels", (A["show_nav"], A["show_bm"], A["show_layers"]), (A["show_hist"], A["show_mk"]))
        t.group("Language", A["language"])
        r.setCurrentIndex(1)

    def _page_spin_widget(self):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 8, 0, 0)
        self.page_spin = QSpinBox()
        self.page_spin.setMinimum(1)
        self.page_spin.setFixedWidth(64)
        self.page_spin.editingFinished.connect(lambda: self._page_typed())
        self.page_total = QLabel("/ 0")
        h.addWidget(self.page_spin)
        h.addWidget(self.page_total)
        return w

    def _style_widget(self):
        """Colour, width, line type, line ends, fill and opacity – for new drawings and for selected markups."""
        from dialogs import color_button
        import pymupdf as _p
        w = QWidget()
        g = QGridLayout(w)
        g.setContentsMargins(0, 2, 0, 0)
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(2)
        o = self.opts
        self.col_btn = color_button(QColor.fromRgbF(*o["color"]))
        self.width_box = QComboBox()
        for x in ("0.5", "1", "1.5", "2", "3", "4", "6", "8"):
            self.width_box.addItem(x)
        self.width_box.setCurrentText(f"{o['width']:g}")
        self.dash_box = QComboBox()
        for key, label in (("solid", "━━━  Solid"), ("dashed", "─ ─ ─  Dashed"), ("dotted", "·······  Dotted"),
                           ("dashdot", "─ · ─  Dash-dot")):
            self.dash_box.addItem(label, key)
        self.dash_box.setCurrentIndex(max(0, self.dash_box.findData(o.get("dash", "solid"))))
        ends = [("None", _p.PDF_ANNOT_LE_NONE), ("→ Open arrow", _p.PDF_ANNOT_LE_OPEN_ARROW),
                ("▶ Closed arrow", _p.PDF_ANNOT_LE_CLOSED_ARROW), ("● Circle", _p.PDF_ANNOT_LE_CIRCLE),
                ("■ Square", _p.PDF_ANNOT_LE_SQUARE), ("◆ Diamond", _p.PDF_ANNOT_LE_DIAMOND),
                ("| Bar", _p.PDF_ANNOT_LE_BUTT), ("/ Slash", _p.PDF_ANNOT_LE_SLASH)]
        self.start_box, self.end_box = QComboBox(), QComboBox()
        for box, key in ((self.start_box, "start"), (self.end_box, "end")):
            for label, v in ends:
                box.addItem(label, v)
            box.setCurrentIndex(max(0, box.findData(int(o.get(key, 0)))))
        self.fill_chk = QCheckBox("Fill")
        self.fill_chk.setChecked(bool(o.get("fill_on")))
        self.fill_btn = color_button(QColor.fromRgbF(*o.get("fill", (1.0, 0.9, 0.6))))
        self.op_box = QComboBox()
        for v in (100, 75, 50, 25):
            self.op_box.addItem(f"{v} %", v / 100)
        self.op_box.setCurrentIndex(max(0, self.op_box.findData(float(o.get("opacity", 1.0)))))
        g.addWidget(QLabel("Colour"), 0, 0)
        g.addWidget(self.col_btn, 0, 1)
        g.addWidget(QLabel("Width"), 0, 2)
        g.addWidget(self.width_box, 0, 3)
        g.addWidget(QLabel("Line"), 0, 4)
        g.addWidget(self.dash_box, 0, 5)
        g.addWidget(QLabel("Start"), 1, 0)
        g.addWidget(self.start_box, 1, 1, 1, 3)
        g.addWidget(QLabel("End"), 1, 4)
        g.addWidget(self.end_box, 1, 5)
        g.addWidget(self.fill_chk, 2, 0)
        g.addWidget(self.fill_btn, 2, 1)
        g.addWidget(QLabel("Opacity"), 2, 2)
        g.addWidget(self.op_box, 2, 3)
        self.apply_style_btn = QPushButton("Apply to selected")
        self.apply_style_btn.setToolTip("Give the selected markups (Select objects tool) this style")
        self.apply_style_btn.clicked.connect(self._apply_style_selected)
        g.addWidget(self.apply_style_btn, 2, 4, 1, 2)
        self.col_btn.changed.connect(self._style_changed)
        self.fill_btn.changed.connect(self._style_changed)
        self.fill_chk.toggled.connect(self._style_changed)
        for box in (self.width_box, self.dash_box, self.start_box, self.end_box, self.op_box):
            box.currentIndexChanged.connect(self._style_changed)
        return w

    def _apply_style_selected(self):
        v = self.cur()
        if not v or not v.style_selection(self.opts):
            self.statusBar().showMessage("Select markups first: Select objects tool, then click them.", 5000)

    def _scale_widget(self):
        w = QWidget()
        h = QVBoxLayout(w)
        h.setContentsMargins(0, 4, 0, 0)
        self.unit_box = QComboBox()
        self.unit_box.addItems(list(eng.UNITS))
        self.unit_box.setCurrentText(self.store.get("unit", "m"))
        self.unit_box.currentTextChanged.connect(self._unit_changed)
        self.scale_label = QLabel("Scale: not set")
        h.addWidget(QLabel("Show results in"))
        h.addWidget(self.unit_box)
        h.addWidget(self.scale_label)
        return w

    def _style_changed(self, *_):
        o = self.opts
        o["color"] = self.col_btn.color()
        o["width"] = float(self.width_box.currentText())
        o["dash"] = self.dash_box.currentData()
        o["start"], o["end"] = int(self.start_box.currentData()), int(self.end_box.currentData())
        o["fill_on"], o["fill"] = self.fill_chk.isChecked(), self.fill_btn.color()
        o["opacity"] = float(self.op_box.currentData())
        for k in ("color", "width", "dash", "start", "end", "fill_on", "fill", "opacity"):
            self.store.set(k, list(o[k]) if isinstance(o[k], tuple) else o[k])
        v = self.cur()
        if v and v.tool == "objects" and "annot" in v.selection_kinds():
            v.style_selection(o)          # selected markups follow the style right away

    def _unit_changed(self, u):
        v = self.cur()
        if v:
            v.set_unit(u)
        self.store.set("unit", u)

    # ------------------------------------------------------------------
    # theme
    # ------------------------------------------------------------------
    def apply_theme(self):
        t = DARK if self.dark else LIGHT
        app = QApplication.instance()
        app.setPalette(make_palette(t))
        app.setStyleSheet(make_stylesheet(t))
        for a, name in self.icon_actions:
            a.setIcon(make_icon(name, t["ink"], t["accent"], 32))
        self.home.set_theme(t["logo"])
        night = self.A["night"].isChecked() or self.dark and False
        for v in self.viewers():
            v.set_night(self.A["night"].isChecked())
        self.home.setStyleSheet(f"QLabel#hint {{ color: {t['muted']}; }}")

    def toggle_dark(self):
        self.dark = self.A["dark"].isChecked()
        self.store.set("dark", self.dark)
        self.apply_theme()

    def toggle_night(self):
        on = self.A["night"].isChecked()
        self.store.set("night", on)
        for v in self.viewers():
            v.set_night(on)

    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    # ------------------------------------------------------------------
    # documents and tabs
    # ------------------------------------------------------------------
    def open_dialog(self):
        start = str(Path(self.cur().path).parent) if self.cur() and self.cur().path else ""
        files, _ = QFileDialog.getOpenFileNames(self, "Open PDF", start, "PDF files (*.pdf);;All files (*)")
        for f in files:
            self.open_path(f)

    def open_path(self, path):
        path = os.path.abspath(path)
        for i, v in enumerate(self.viewers(), 1):
            if v.path and os.path.abspath(v.path) == path:
                self.tabs.setCurrentIndex(i)
                return
        if not os.path.isfile(path):
            QMessageBox.warning(self, APP_NAME, f"The file was not found:\n{path}")
            self.store.remove_recent(path)
            self.home.refresh_recent()
            return
        v = Viewer(self)
        try:
            ok = v.load(path)
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, APP_NAME, f"Could not open this file:\n{ex}")
            v.deleteLater()
            return
        if not ok:
            v.deleteLater()
            return
        v.set_night(self.A["night"].isChecked())
        v.pageChanged.connect(self._page_changed)
        v.stateChanged.connect(self._state_changed)
        v.selectionChanged.connect(self.update_actions)
        v.toolChanged.connect(self._tool_changed)
        v.message.connect(lambda m: self.statusBar().showMessage(m, 6000))
        v.stampChanged.connect(self._stamp_sync)
        v.requestNote.connect(self._ask_note)
        v.requestText.connect(self._ask_text)
        v.requestAnnot.connect(self._ask_annot)
        v.requestContext.connect(self._context_menu)
        v.requestCalibrate.connect(self._calibrate)
        v.requestObjectMenu.connect(self._object_menu)
        v.requestImageSize.connect(self._image_size)
        v.requestTableEdit.connect(self._table_edit)
        v.layersChanged.connect(lambda: self.layers.refresh())
        v.requestPrintArea.connect(lambda idx, clip: self.print_doc({'range': 'area'}, area=(idx, clip)))
        self.stack.addWidget(v)
        idx = self.tabs.addTab(Path(path).name)
        self.tabs.setTabToolTip(idx, path)
        self.tabs.setCurrentIndex(idx)
        self.store.add_recent(path)
        self.store.save()
        self.home.refresh_recent()
        v.setFocus()

    def _tab_changed(self, i):
        if i < 0 or "t_select" not in self.A:
            return
        self.stack.setCurrentIndex(i)
        v = self.cur()
        self.A["t_select"].setChecked(True)
        if v:
            tool = v.tool or "select"
            if "t_" + tool in self.A:
                self.A["t_" + tool].setChecked(True)
            self.setWindowTitle(f"{Path(v.path).name} – {APP_NAME}")
            self.unit_box.blockSignals(True)
            self.unit_box.setCurrentText(v.unit)
            self.unit_box.blockSignals(False)
        else:
            self.setWindowTitle(APP_NAME)
        for p in self.all_panels:
            p.bind(v)
        self._page_changed(v.current_page() if v else 0)
        self._sync_status()
        self.update_actions()

    def _close_tab(self, i):
        if i <= 0:
            return
        v = self.stack.widget(i)
        if v.modified:
            name = Path(v.path).name
            r = QMessageBox.question(self, APP_NAME, f"Save the changes to “{name}”?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if r == QMessageBox.Cancel:
                return
            if r == QMessageBox.Save and not self._save_viewer(v):
                return
        self.store.save()
        for p in self.all_panels:
            p.bind(None)
        self.stack.removeWidget(v)
        self.tabs.removeTab(i)
        v.close_doc()
        v.deleteLater()
        self._tab_changed(self.tabs.currentIndex())

    def closeEvent(self, e):
        for i in range(self.stack.count() - 1, 0, -1):
            v = self.stack.widget(i)
            if v.modified:
                self.tabs.setCurrentIndex(i)
                name = Path(v.path).name
                r = QMessageBox.question(self, APP_NAME, f"Save the changes to “{name}”?",
                                         QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
                if r == QMessageBox.Cancel or (r == QMessageBox.Save and not self._save_viewer(v)):
                    e.ignore()
                    return
        for v in self.viewers():
            v.save_state()
        for k, val in self.opts.items():
            if k not in ("hl_color",):
                self.store.set(k, list(val) if isinstance(val, tuple) else val)
        self.home.stop_search()
        self.store.save()
        e.accept()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        imgs = []
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p.lower().endswith(".pdf"):
                self.open_path(p)
            elif p.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".gif", ".webp")):
                imgs.append(p)
        if imgs:
            v = self.cur()
            hit = None
            if v is not None and v.pages:
                gp = self.mapToGlobal(e.position().toPoint())
                for w in v.pages:
                    q = w.mapFromGlobal(gp)
                    if w.isVisible() and w.rect().contains(q):
                        hit = (w.index, q.x() / v.zoom, q.y() / v.zoom)
                        break
            if hit:          # dropped on a page: the pictures go right there
                from PySide6.QtGui import QImage
                for n, f in enumerate(imgs):
                    v.place_picture(QImage(f), hit[0], (hit[1] + 15 * n, hit[2] + 15 * n))
            else:
                self.images_to_pdf(imgs)

    # ------------------------------------------------------------------
    # viewer events
    # ------------------------------------------------------------------
    def _page_changed(self, i):
        v = self.cur()
        if self.sender() is not None and isinstance(self.sender(), Viewer) and self.sender() is not v:
            return
        n = len(v.pages) if v else 0
        self.page_spin.blockSignals(True)
        self.page_spin.setMaximum(max(1, n))
        self.page_spin.setValue(i + 1 if n else 1)
        self.page_spin.blockSignals(False)
        self.page_total.setText(f"/ {n}")
        if v:
            self.thumbs.set_current(i)
            self.scale_label.setText(v.scale_text(i))
            self.lbl_scale.setText(v.scale_text(i))
        else:
            self.lbl_scale.setText("")
            self.scale_label.setText("Scale: not set")

    def _page_typed(self):
        v = self.cur()
        if v:
            v.goto_page(self.page_spin.value() - 1)

    def _state_changed(self):
        v = self.sender()
        if isinstance(v, Viewer):
            i = self.stack.indexOf(v)
            if i > 0:
                self.tabs.setTabText(i, ("● " if v.modified else "") + Path(v.path).name)
                self.tabs.setTabToolTip(i, v.path)
        if v is self.cur() or v is None:
            self.refresh_timer.start(120)
            self._sync_status()
            self.update_actions()

    def refresh_panels(self):
        v = self.cur()
        if not v:
            return
        # thumbnails only when the page count / order may have changed
        self.history.refresh()
        self.markups.refresh()
        self.bookmarks.refresh()
        self.layers.refresh()
        sig = (len(v.pages), v.pos, v.hist_off, id(v.doc))
        if getattr(v, "_thumb_sig", None) != sig:
            v._thumb_sig = sig
            self.thumbs.refresh()
        self._page_changed(v.current_page())

    def _sync_status(self):
        v = self.cur()
        self.zoom_box.setEnabled(bool(v))
        if v:
            self.zoom_box.setCurrentText(f"{v.zoom * 100:.0f}%")
            self.setWindowTitle(("● " if v.modified else "") + f"{Path(v.path).name} – {APP_NAME}")

    def _zoom_typed(self):
        v = self.cur()
        if not v:
            return
        try:
            z = float(self.zoom_box.currentText().replace("%", "").strip()) / 100
        except ValueError:
            return
        v.set_zoom(z)

    def zoom_by(self, f):
        v = self.need()
        if v:
            v.set_zoom(v.zoom * f)

    def _tool_changed(self, name):
        key = "t_" + name
        a = self.A.get(key)
        self.tool_group.blockSignals(True)
        (a or self.A["t_select"]).setChecked(True)
        self.tool_group.blockSignals(False)

    def tool(self, name):
        v = self.need()
        if not v:
            self.A["t_select"].setChecked(True)
            return
        v.set_tool(name)
        hints = {"objects": "Click a line or image to select it. Drag a box: left→right = fully inside, "
                            "right→left = touching. Shift adds. Delete removes. Drag an image to move it, its corners to resize.",
                 "note": "Click where the note should go.", "text": "Click where the text should start.",
                 "table": "Drag a box on the page where the table should go.",
                 "count": "Click on each item to count it. Choose what you count in the ribbon. Esc to stop.",
                 "print_area": "Drag a rectangle around the part you want to print.",
                 "len": "Click points along the line; double-click or Enter to finish. Shift = straight lines.",
                 "area": "Click the corners; double-click or Enter to finish. Shift = straight lines.",
                 "calib": "Drag along something with a known length (a dimension line, for example).",
                 "pen": "Draw with the mouse.", "hand": "Drag the page to move it."}
        if name in hints:
            self.statusBar().showMessage(hints[name], 8000)

    def update_actions(self):
        v = self.cur()
        has = v is not None
        for n in self.needs_doc:
            self.A[n].setEnabled(has)
        sel = bool(has and v.has_selection())
        for n in self.needs_sel:
            self.A[n].setEnabled(sel)
        self.A["undo"].setEnabled(bool(has and v.can_undo()))
        self.A["redo"].setEnabled(bool(has and v.can_redo()))
        self.A["save"].setEnabled(bool(has and v.modified))

    def toggle_snap(self):
        self.opts["snap"] = self.A["snap"].isChecked()
        self.store.set("snap", self.opts["snap"])

    def show_panel(self, dock, panel):
        dock.show()
        dock.tw.setCurrentWidget(panel)

    def focus_find(self):
        if not self.need():
            return
        self.show_panel(self.right, self.search)
        v = self.cur()
        if v.has_selection():
            self.search.edit.setText(v.selected_text().split("\n")[0][:80])
        self.search.focus()

    # ------------------------------------------------------------------
    # file actions
    # ------------------------------------------------------------------
    def _fill_recent(self):
        m = self.recent_menu
        m.clear()
        rec = self.store.recent()[:12]
        if not rec:
            m.addAction("(no recent files)").setEnabled(False)
        for r in rec:
            m.addAction(Path(r["path"]).name, lambda *_, p=r["path"]: self.open_path(p)).setToolTip(r["path"])

    def _save_viewer(self, v):
        try:
            v.save()
            return True
        except Exception as ex:  # noqa: BLE001
            r = QMessageBox.warning(self, APP_NAME, f"Could not save here:\n{ex}\n\nSave under another name?",
                                    QMessageBox.Yes | QMessageBox.No)
            return r == QMessageBox.Yes and self._save_as_viewer(v)

    def _save_as_viewer(self, v, copy=False):
        base = str(Path(v.path).with_name(Path(v.path).stem + ("_copy" if copy else "") + ".pdf"))
        f, _ = QFileDialog.getSaveFileName(self, "Save a copy" if copy else "Save as", base, "PDF files (*.pdf)")
        if not f:
            return False
        if copy:
            v.write_to(f)
            self.statusBar().showMessage(f"Saved a copy: {f}", 6000)
            return True
        v.save(f)
        self.tabs.setTabText(self.stack.indexOf(v), Path(f).name)
        self.store.add_recent(f)
        return True

    def save(self):
        v = self.need()
        if v:
            if self._save_viewer(v):
                self.statusBar().showMessage("Saved.", 3000)

    def save_as(self, copy=False):
        v = self.need()
        if v:
            self._save_as_viewer(v, copy)

    def print_doc(self, preset=None, area=None, to_pdf=False):
        v = self.need()
        if not v:
            return
        import printing
        src = dict(data=v.snapshot_bytes(), name=Path(v.path).name, path=v.path, cur=v.current_page(),
                   view=v.visible_clip(), area=area,
                   scales={i: v.scale_for(i) for i in range(len(v.pages)) if v.scale_for(i)},
                   thumbs=self.thumbs.selected_pages())
        d = printing.PrintCenter(self, self.store, src, preset or {})
        if to_pdf:
            d.b_pdf.setFocus()
            d.b_print.setDefault(False)
            d.b_pdf.setDefault(True)
        d.exec()

    def compare(self):
        v = self.need()
        if not v:
            return
        import compare
        others = [w.path for w in self.viewers() if w is not v and w.path]
        compare.CompareDialog(self, v.snapshot_bytes(), Path(v.path).name, v.current_page(), others).exec()

    def _count_widget(self):
        from dialogs import color_button
        import viewer as _v
        w = QWidget()
        g = QGridLayout(w)
        g.setContentsMargins(0, 2, 0, 0)
        g.setVerticalSpacing(2)
        self.count_box = QComboBox()
        self.count_box.setEditable(True)
        self.count_box.addItems(["Item", "Door", "Window", "Column", "Light", "Socket", "Sprinkler", "AC unit"])
        self.count_box.setCurrentText(self.opts.get("count_group", "Item"))
        self.count_box.setMinimumWidth(120)
        self.sym_box = QComboBox()
        for shp in _v.COUNT_SHAPES:
            self.sym_box.addItem(f"{_v.SYMBOL_CHAR[shp]}  {shp.capitalize()}", shp)
        self.sym_col = color_button("#CC1111")
        g.addWidget(QLabel("Count what"), 0, 0)
        g.addWidget(self.count_box, 0, 1, 1, 2)
        g.addWidget(QLabel("Symbol"), 1, 0)
        g.addWidget(self.sym_box, 1, 1)
        g.addWidget(self.sym_col, 1, 2)
        self.count_box.currentTextChanged.connect(self._count_group_changed)
        self.sym_box.currentIndexChanged.connect(self._count_style_changed)
        self.sym_col.changed.connect(self._count_style_changed)
        self._count_group_changed(self.count_box.currentText())
        return w

    def _count_group_changed(self, t):
        import viewer as _v
        self.opts["count_group"] = t
        st = self.opts["count_styles"].get(t) or _v.default_count_style(t)
        self._count_sync = True
        self.sym_box.setCurrentIndex(max(0, self.sym_box.findData(st["shape"])))
        self.sym_col.c = QColor.fromRgbF(*st["color"])
        self.sym_col.paint()
        self._count_sync = False

    def _count_style_changed(self, *_):
        if getattr(self, "_count_sync", False):
            return
        g = self.count_box.currentText().strip() or "Item"
        self.opts["count_styles"][g] = {"shape": self.sym_box.currentData(), "color": list(self.sym_col.color())}
        self.store.set("count_styles", self.opts["count_styles"])

    def count_legend(self):
        v = self.need()
        if not v:
            return
        if not v.count_totals():
            self.statusBar().showMessage("Nothing counted yet. Use Count, then click the items.", 5000)
            return
        v.begin_table(v.count_legend_spec())

    def _temp_pdf(self, v):
        fd, tmp = tempfile.mkstemp(suffix=".pdf")
        os.close(fd)
        Path(tmp).write_bytes(v.snapshot_bytes())
        return tmp

    def to_word(self):
        v = self.need()
        if not v:
            return
        dst, _ = QFileDialog.getSaveFileName(self, "Save as Word", str(Path(v.path).with_suffix(".docx")), "Word (*.docx)")
        if not dst:
            return
        src = self._temp_pdf(v)
        prog = QProgressDialog("Converting to Word…\nLarge files can take a few minutes.", None, 0, 0, self)
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(0)
        th = dialogs.ConvertThread(src, dst)
        self.threads.append(th)

        def done(p):
            prog.close()
            os.remove(src)
            self.statusBar().showMessage(f"Saved {p}", 8000)
            QMessageBox.information(self, APP_NAME, f"Word file saved:\n{p}")

        def failed(msg):
            prog.close()
            if os.path.exists(src):
                os.remove(src)          # never leave a (decrypted) copy in Temp
            QMessageBox.warning(self, APP_NAME, f"Conversion failed:\n{msg}")
        th.done.connect(done)
        th.failed.connect(failed)
        th.start()

    def to_images(self):
        v = self.need()
        if not v:
            return
        d = dialogs.ExportImagesDialog(self, len(v.doc), v.current_page())
        if d.exec() == QDialog.Accepted:
            n, folder = d.run(v.snapshot_bytes(), Path(v.path).stem, self)
            QMessageBox.information(self, APP_NAME, f"{n} image(s) saved in:\n{folder}")

    def to_text(self):
        v = self.need()
        if not v:
            return
        dst, _ = QFileDialog.getSaveFileName(self, "Save text", str(Path(v.path).with_suffix(".txt")), "Text (*.txt)")
        if dst:
            with v._base_rotation():
                txt = "\n\n".join(f"--- Page {i + 1} ---\n" + pg.get_text() for i, pg in enumerate(v.doc))
            Path(dst).write_text(txt, encoding="utf-8")
            self.statusBar().showMessage(f"Saved {dst}", 6000)

    def properties(self):
        v = self.need()
        if v:
            dialogs.PropertiesDialog(self, v).exec()

    def split(self):
        v = self.need()
        if not v:
            return
        d = dialogs.SplitDialog(self, v.snapshot_bytes(), v.path, v.doc.get_toc())
        while d.exec() == QDialog.Accepted:
            try:
                paths = d.run()
            except ValueError as ex:
                QMessageBox.warning(self, APP_NAME, str(ex))
                continue
            QMessageBox.information(self, APP_NAME, f"Created {len(paths)} file(s) in:\n{d.folder.text()}")
            break

    def merge(self):
        v = self.cur()
        d = dialogs.MergeDialog(self, [v.path] if v and v.path and not v.modified else [])
        if d.exec() != QDialog.Accepted:
            return
        files = d.files()
        if len(files) < 2:
            QMessageBox.information(self, APP_NAME, "Add at least two files.")
            return
        dst, _ = QFileDialog.getSaveFileName(self, "Save merged file", str(Path(files[0]).with_name("merged.pdf")),
                                             "PDF files (*.pdf)")
        if dst:
            dialogs.merge_files(files, dst)
            self.open_path(dst)

    # ------------------------------------------------------------------
    # editing
    # ------------------------------------------------------------------
    def annotate(self, kind):
        v = self.need()
        if v:
            if v.has_selection():
                v.annotate_selection(kind)
            else:
                self.statusBar().showMessage("Select some text first (drag over it).", 4000)

    def highlight_note(self):
        v = self.need()
        if v and v.has_selection():
            idx = v.sel[0]
            v.annotate_selection("highlight")
            xs = [a.xref for a in v.doc[idx].annots()]
            if xs:
                v.open_note(idx, xs[-1])

    def copy_text(self):
        v = self.cur()
        if v and v.copy_selection():
            self.statusBar().showMessage("Copied.", 2000)

    def edit_text(self):
        """With text selected: change it right there. Without: click any text line to change it."""
        v = self.need()
        if not v:
            return
        if v.has_selection():
            v.begin_inline_edit()
            return
        v.set_tool("textedit")
        self.statusBar().showMessage("Click on the text you want to change. Esc to stop.", 8000)

    def delete_text(self):
        v = self.need()
        if v and v.has_selection():
            v.delete_selected_text()

    def redact(self):
        v = self.need()
        if v and v.has_selection():
            box = QMessageBox(self)
            box.setWindowTitle(tr("Redact"))
            box.setIcon(QMessageBox.Question)
            box.setText(tr("Cover the selected text permanently. The letters under it are removed from the file."))
            black = box.addButton(tr("■ Black"), QMessageBox.AcceptRole)
            white = box.addButton(tr("□ White"), QMessageBox.AcceptRole)
            box.addButton(QMessageBox.Cancel)
            last = self.store.get("redact_color", "black")
            box.setDefaultButton(white if last == "white" else black)
            box.exec()
            if box.clickedButton() in (black, white):
                c = "white" if box.clickedButton() is white else "black"
                self.store.set("redact_color", c)
                v.delete_selected_text(redact=True, color=(1, 1, 1) if c == "white" else (0, 0, 0))

    def _ask_text(self, idx, pt):
        v = self.sender()
        d = dialogs.TextDialog(self, "Add text", "", size=12, color=self.opts["color"] if False else (0, 0, 0))
        if d.exec() == QDialog.Accepted:
            x = d.values()
            if x["text"]:
                v.add_text(idx, pt, x["text"], x["size"], x["color"], x["bold"], x["italic"])

    def _ask_note(self, idx, pt):
        v = self.sender()
        d = dialogs.TextDialog(self, "Note", "", note=True)
        if d.exec() == QDialog.Accepted and d.values()["text"]:
            v.add_note(idx, pt, d.values()["text"])

    def _ask_annot(self, idx, xref):
        v = self.sender()
        d = dialogs.TextDialog(self, "Comment", v.annot_content(idx, xref), note=True)
        bb = d.findChild(QDialogButtonBox)
        bb.addButton("Delete", QDialogButtonBox.DestructiveRole).clicked.connect(lambda: d.done(2))
        r = d.exec()
        if r == QDialog.Accepted:
            v.set_annot_content(idx, xref, d.values()["text"])
        elif r == 2:
            v.delete_annot(idx, xref)

    def _context_menu(self, idx, pt, gpos):
        v = self.sender()
        m = QMenu(self)
        if v.has_selection():
            m.addAction(self.A["copy"])
            sel_all = m.addAction("Select all text on this page")
            m.addSeparator()
            for k in ("highlight", "underline", "strike", "hlnote"):
                m.addAction(self.A[k])
            m.addSeparator()
            for k in ("edit_text", "delete_text", "redact"):
                m.addAction(self.A[k])
            m.addSeparator()
            m.addAction(self.A["translate"])
            find = m.addAction("Find this text in the file")
            m.addSeparator()
        else:
            sel_all = find = None
        t = m.addAction("Add text here")
        n = m.addAction("Add note here…")
        s = m.addAction("Place signature / stamp…")
        pick = m.exec(gpos)
        if pick is None:
            return
        if pick == t:
            v.begin_inline_add(idx, pt)
        elif pick == n:
            self._ctx_note(v, idx, pt)
        elif pick == s:
            self.stamp_library()
        elif pick == sel_all:
            v.select_all_page(idx)
        elif pick == find:
            self.focus_find()
            self.search.go()

    def _ctx_note(self, v, idx, pt):
        d = dialogs.TextDialog(self, "Note", "", note=True)
        if d.exec() == QDialog.Accepted and d.values()["text"]:
            v.add_note(idx, pt, d.values()["text"])

    def add_image(self):
        v = self.need()
        if not v:
            return
        f, _ = QFileDialog.getOpenFileName(self, "Choose an image", "", "Images (*.png *.jpg *.jpeg *.bmp)")
        if f:
            from PySide6.QtGui import QImage
            img = QImage(f)
            if img.isNull():
                QMessageBox.warning(self, APP_NAME, "Could not read this image.")
                return
            v.begin_place_image(dialogs.png_bytes(img), img.width() / img.height(), repeat=False, kind="picture")

    def paste_picture(self):
        v = self.need()
        if v and not v.paste_picture():
            self.statusBar().showMessage(tr("There is no picture on the clipboard."), 5000)

    def stamp_library(self):
        v = self.need()
        if not v:
            return
        d = dialogs.StampLibrary(self)
        if d.exec() == QDialog.Accepted and d.chosen:
            v.begin_place_image(*d.chosen)

    def _stamp_widget(self):
        w = QWidget()
        g = QVBoxLayout(w)
        g.setContentsMargins(0, 2, 0, 0)
        g.setSpacing(2)
        o = self.opts
        self.st_w = QSpinBox()
        self.st_w.setRange(5, 400)
        self.st_w.setSuffix(" mm")
        self.st_w.setValue(int(o["stamp_w"]))
        self.st_a = QSpinBox()
        self.st_a.setRange(-180, 180)
        self.st_a.setSuffix(" °")
        self.st_a.setValue(int(o["stamp_angle"]))
        self.st_j = QSpinBox()
        self.st_j.setRange(0, 90)
        self.st_j.setPrefix("± ")
        self.st_j.setSuffix(" °")
        self.st_j.setValue(int(o["stamp_jitter"]))
        self.st_r = QCheckBox("Keep stamping (Esc to stop)")
        self.st_r.setChecked(o["stamp_repeat"])
        for lab, wd in (("Width", self.st_w), ("Rotation", self.st_a), ("Random", self.st_j)):
            row = QHBoxLayout()
            l = QLabel(lab)
            l.setFixedWidth(52)
            row.addWidget(l)
            row.addWidget(wd)
            g.addLayout(row)
            wd.valueChanged.connect(self._stamp_changed)
        g.addWidget(self.st_r)
        self.st_r.toggled.connect(self._stamp_changed)
        return w

    def _stamp_changed(self, *_):
        o = self.opts
        o["stamp_w"], o["stamp_angle"] = float(self.st_w.value()), float(self.st_a.value())
        o["stamp_jitter"], o["stamp_repeat"] = float(self.st_j.value()), self.st_r.isChecked()
        v = self.cur()
        if v:
            v.new_angle()
            for p in v.pages:
                p.update()

    def _stamp_sync(self):
        """Keys + - [ ] in the viewer changed the stamp: show it in the ribbon."""
        o = self.opts
        for wd, val in ((self.st_w, int(round(o["stamp_w"]))), (self.st_a, int(round(o["stamp_angle"])))):
            wd.blockSignals(True)
            wd.setValue(val)
            wd.blockSignals(False)

    def _object_menu(self, idx, pt, gpos):
        v = self.sender()
        m = QMenu(self)
        n = len(v.osel["items"]) if v.osel else 0
        acts = {}
        if n:
            acts[m.addAction(tr("Delete selected") + f" ({n})")] = ("del",)
            one = v._single(idx)
            if one and one[0] == "text":
                acts[m.addAction(tr("Edit text"))] = ("text", one[1])
            elif one:
                acts[m.addAction(tr("Size and position…"))] = ("cmd", "size")
                if one[0] == "table":
                    acts[m.addAction(tr("Edit table"))] = ("cmd", "edit")
                if one[0] in ("image", "table"):
                    acts[m.addAction(tr("Fit page width"))] = ("fit", one, "width")
                    acts[m.addAction(tr("Fit whole page"))] = ("fit", one, "page")
                    acts[m.addAction(tr("Centre on page"))] = ("fit", one, "center")
                    if one[0] == "image":
                        acts[m.addAction(tr("Copy picture") + "  (Ctrl+C)")] = ("copy",)
                    acts[m.addAction(tr("Turn left"))] = ("cmd", "rot", -90)
                    acts[m.addAction(tr("Turn right"))] = ("cmd", "rot", 90)
                    acts[m.addAction(tr("Mirror"))] = ("cmd", "flip")
                    acts[m.addAction(tr("To front"))] = ("cmd", "front")
                    for x in (75, 50, 25, 100):
                        acts[m.addAction(tr("Opacity") + f" {x} %")] = ("cmd", "opacity", x / 100)
            if "annot" in v.selection_kinds():
                acts[m.addAction(tr("Apply current style"))] = ("style",)
            lays = v.selected_layers()
            if lays:
                m.addSeparator()
                for x, name in lays.items():
                    acts[m.addAction(tr("Delete the whole layer") + f" “{name}”…")] = ("layer", x, name)
                    acts[m.addAction(tr("Hide layer") + f" “{name}”")] = ("hide", x)
        else:
            m.addAction(tr("Nothing selected")).setEnabled(False)
        m.addSeparator()
        acts[m.addAction(tr("Select all objects") + "  (Ctrl+A)")] = ("all",)
        acts[m.addAction(tr("Back to text selection"))] = ("exit",)
        pick = m.exec(gpos)
        a = acts.get(pick)
        if not a:
            return
        if a[0] == "del":
            v.delete_selected_objects()
        elif a[0] == "cmd":
            self.obj_cmd(a[1], a[2] if len(a) > 2 else None)
        elif a[0] == "style":
            v.style_selection(self.opts)
        elif a[0] == "layer":
            self.delete_layer(a[1], a[2], v)
        elif a[0] == "hide":
            for l in v.layers():
                if l.get("xref") == a[1] or l.get("text") == v.objects(idx).layers.get(a[1]):
                    v.set_layer(l["number"], False)
            self.layers.refresh()
        elif a[0] == "fit":
            v.fit_item(idx, a[1], a[2])
        elif a[0] == "copy":
            v.copy_picture()
        elif a[0] == "text":
            v.edit_text_block(idx, a[1])
        elif a[0] == "all":
            v.select_all_objects(idx)
        elif a[0] == "exit":
            v.set_tool(None)

    def delete_layer(self, ocg, name, v=None):
        v = v or self.cur()
        if not v:
            return
        msg = tr("Delete everything on the layer") + f" “{name}” " + tr("on all pages? (You can undo this.)")
        if QMessageBox.question(self, APP_NAME, msg) == QMessageBox.Yes:
            v.delete_layer(ocg, name)
            self.layers.refresh()

    def _image_size(self, idx, i, v=None, kind="image"):
        v = v if isinstance(v, Viewer) else (self.sender() if isinstance(self.sender(), Viewer) else self.cur())
        r = v.item_view_rect(idx, (kind, i))
        d = dialogs.ImageSizeDialog(self, r, v.page_sizes[idx])
        if d.exec() == QDialog.Accepted:
            new = d.rect()
            if new != r:
                v.set_item_rect(idx, (kind, i), new)
            ang = d.angle.value()
            if abs(ang) > 0.05 and kind != "annot":
                one = v._single(idx)
                if one:
                    v.rotate_item(idx, one, ang)

    def _table_edit(self, idx, i, v=None):
        v = v if isinstance(v, Viewer) else (self.sender() if isinstance(self.sender(), Viewer) else self.cur())
        spec = v.table_spec(idx, i)
        d = dialogs.TableDialog(self, spec)
        if d.exec() == QDialog.Accepted:
            v.place_table(idx, v.item_view_rect(idx, ("table", i)), d.spec(), replace=("table", i))

    def obj_cmd(self, cmd, arg=None):
        """Commands for the object selected with the Select objects tool."""
        v = self.need()
        if not v:
            return
        if v.tool != "objects" or not v.osel:
            self.A["t_objects"].setChecked(True)
            v.set_tool("objects")
            self.statusBar().showMessage("Click the picture, table or markup first, then use this command again.", 6000)
            return
        idx = v.osel["page"]
        if cmd == "delete":
            v.delete_selected_objects()
            return
        one = v._single(idx)
        if not one:
            self.statusBar().showMessage("Select one object for this command.", 5000)
            return
        kind, i = one
        if cmd == "size":
            self._image_size(idx, i, v, kind)
        elif cmd == "edit":
            if kind == "table":
                self._table_edit(idx, i, v)
            else:
                self.statusBar().showMessage("Select a table first.", 4000)
        elif kind not in ("image", "table"):
            self.statusBar().showMessage("This command works on pictures and tables.", 4000)
        elif cmd == "rot":
            v.rotate_item(idx, one, arg)
        elif cmd == "flip":
            v.flip_item(idx, one)
        elif cmd == "front":
            v.front_item(idx, one)
        elif cmd == "opacity":
            v.opacity_item(idx, one, arg)

    def set_language(self, code):
        if code == self.store.get("lang", "en"):
            return
        self.store.set("lang", code)
        self.store.save()
        msg = ("The language will change when the program starts again. Restart now?" if code == "en" else
               "ستتغير اللغة عند إعادة تشغيل البرنامج. إعادة التشغيل الآن؟")
        if QMessageBox.question(self, APP_NAME, msg) == QMessageBox.Yes and self.close():
            from PySide6.QtCore import QProcess
            args = sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv
            QProcess.startDetached(sys.executable, args)

    def images_to_pdf(self, files=()):
        d = dialogs.ImagesToPdfDialog(self, files, can_insert=self.cur() is not None)
        if d.exec() != QDialog.Accepted or not d.files():
            return
        v = self.cur()
        if d.insert_into_current and v:
            fd, tmp = tempfile.mkstemp(suffix=".pdf")
            os.close(fd)
            d.build(out=tmp).close()
            v.insert_from_pdf(tmp, v.current_page())
            os.remove(tmp)
            return
        first = Path(d.files()[0])
        dst, _ = QFileDialog.getSaveFileName(self, "Save PDF", str(first.with_name(first.stem + ".pdf")), "PDF (*.pdf)")
        if not dst:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            d.build(out=dst).close()
        finally:
            QApplication.restoreOverrideCursor()
        self.open_path(dst)

    def insert_table(self):
        v = self.need()
        if not v:
            return
        d = dialogs.TableDialog(self)
        if d.exec() == QDialog.Accepted:
            v.begin_table(d.spec())

    def show_shortcuts(self):
        rows = [("Open a file", "Ctrl+O"), ("Save", "Ctrl+S"), ("Save as", "Ctrl+Shift+S"), ("Print", "Ctrl+P"),
                ("Close file", "Ctrl+W"), ("Find in the file", "Ctrl+F"), ("Undo / Redo", "Ctrl+Z / Ctrl+Y"),
                ("Copy selected text", "Ctrl+C"), ("Zoom in / out", "Ctrl+= / Ctrl+-  or  Ctrl+mouse wheel"),
                ("Fit width / Fit page / Actual size", "Ctrl+0 / Ctrl+9 / Ctrl+1"), ("Full screen", "F11"),
                ("Scroll sideways", "Shift+mouse wheel"), ("Move the page", "Middle mouse button, or the Hand tool"),
                ("Select a word", "Double-click"), ("Finish text editing", "Ctrl+Enter   (Esc cancels)"),
                ("Finish a length / area measurement", "Double-click or Enter   (Backspace removes a point)"),
                ("Straight lines while measuring", "Hold Shift"), ("Stamp size / rotation", "+  −  /  [  ]"),
                ("Stop a tool", "Esc"), ("This list", "F1")]
        html = "<table cellspacing=6>" + "".join(f"<tr><td>{a}</td><td><b>{b}</b></td></tr>" for a, b in rows) + "</table>"
        box = QMessageBox(self)
        box.setWindowTitle("Keyboard shortcuts")
        box.setText(html)
        box.exec()

    def whats_new(self):
        """Once per version: tell the user what the update brought."""
        last = self.store.get("last_version")
        cur = CREDITS["version"]
        self.store.set("last_version", cur)
        if last and last != cur and WHATS_NEW:
            items = "".join(f"<li>{x}</li>" for x in WHATS_NEW)
            QMessageBox.information(self, APP_NAME, f"<h3>Updated to version {cur}</h3><ul>{items}</ul>")

    def about(self):
        dialogs.AboutDialog(self, (DARK if self.dark else LIGHT)["logo"]).exec()

    def translate_sel(self):
        v = self.need()
        if not v or not v.has_selection():
            self.statusBar().showMessage("Select the text to translate first.", 4000)
            return
        text = v.selected_text().replace("\n", " ").strip()
        d = dialogs.TranslateDialog(self, text, can_replace=len(text) < 600, store=self.store)
        r = d.exec()
        if r == dialogs.TranslateDialog.REPLACE and d.result:
            v.edit_selection(d.result)
        elif r == dialogs.TranslateDialog.NOTE and d.result:
            idx, rects = v.selection_rects(view=True)
            v.add_note(idx, QPointF(rects[0].x0, rects[0].y0), d.result)

    def reviewer_name(self, ask=False):
        name = self.store.get("reviewer", "")
        if ask or not name:
            name, ok = QInputDialog.getText(self, tr("Review stamp"), tr("Your name on review stamps:"),
                                            text=name or os.environ.get("USERNAME", ""))
            if not ok:
                return None
            self.store.set("reviewer", name.strip())
        return self.store.get("reviewer", "")

    def review_stamp(self, key):
        v = self.need()
        name = self.reviewer_name() if v else None
        if v and name is not None:
            v.begin_place_image(*dialogs.review_stamp_png(key, name))

    def to_dxf(self):
        v = self.need()
        if not v:
            return
        import cad_export
        pages = [v.current_page()]
        if len(v.doc) > 1:
            b = QMessageBox(self)
            b.setWindowTitle(tr("PDF to AutoCAD"))
            b.setText(tr("Which pages?"))
            one = b.addButton(tr("This page"), QMessageBox.AcceptRole)
            every = b.addButton(tr("All pages"), QMessageBox.AcceptRole)
            b.addButton(QMessageBox.Cancel)
            b.exec()
            if b.clickedButton() not in (one, every):
                return
            if b.clickedButton() is every:
                pages = list(range(len(v.doc)))
        base = (v.path or "drawing").rsplit(".", 1)[0] + ".dxf"
        f, _ = QFileDialog.getSaveFileName(self, tr("PDF to AutoCAD"), base, "AutoCAD DXF (*.dxf)")
        if not f:
            return
        scaled = all(v.scales.get(p) or v.scale_default for p in pages)

        def mm(p):
            return v.scale_for(p) or eng.PT_MM          # real millimetres per point, or paper millimetres
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            n = cad_export.export_dxf(v.doc, pages, f, mm)
        except Exception as ex:  # noqa: BLE001 - shown to the user
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, APP_NAME, f"{tr('Could not export')}:\n{ex}")
            return
        QApplication.restoreOverrideCursor()
        size = tr("at real size (millimetres) using the page scale") if scaled else \
            tr("at paper size in millimetres – set the scale first (Measure tab) to get real sizes")
        QMessageBox.information(self, APP_NAME, f"{tr('Saved')} {f}\n\n"
                                f"{n['lines']} {tr('lines')}, {n['texts']} {tr('texts')}, {n['fills']} {tr('fills')}, "
                                f"{n['pictures']} {tr('pictures')}\n{size}")

    def export_takeoff(self):
        v = self.need()
        if not v:
            return
        items = v.list_markups()
        if not items:
            QMessageBox.information(self, APP_NAME, tr("There are no measurements, counts or comments to export."))
            return
        import takeoff
        base = (v.path or "takeoff").rsplit(".", 1)[0] + "_quantities.xlsx"
        f, _ = QFileDialog.getSaveFileName(self, tr("Export to Excel"), base, "Excel (*.xlsx)")
        if not f:
            return
        try:
            n = takeoff.export_xlsx(items, v.unit, f, os.path.basename(v.path or ""))
        except Exception as ex:  # noqa: BLE001 - e.g. the file is open in Excel
            QMessageBox.warning(self, APP_NAME, f"{tr('Could not export')}:\n{ex}")
            return
        self.statusBar().showMessage(f"{tr('Saved')} {f}  ({n['measurements']} / {n['counts']} / {n['comments']})", 8000)
        if hasattr(os, "startfile"):
            os.startfile(f)

    def date_stamp(self):
        v = self.need()
        if v:
            v.begin_place_image(*dialogs.date_stamp_png())

    # ------------------------------------------------------------------
    # pages
    # ------------------------------------------------------------------
    def target_pages(self):
        v = self.cur()
        sel = self.thumbs.selected_pages()
        return sel if sel else [v.current_page()]

    def del_pages(self):
        v = self.need()
        if not v:
            return
        pages = self.target_pages()
        if len(pages) >= len(v.doc):
            QMessageBox.information(self, APP_NAME, "A PDF needs at least one page.")
            return
        txt = ", ".join(str(p + 1) for p in pages)
        if QMessageBox.question(self, APP_NAME, f"Delete page {txt}?\n(You can undo this.)") == QMessageBox.Yes:
            v.delete_pages(pages)

    def ins_blank(self):
        v = self.need()
        if v:
            v.insert_blank(v.current_page())

    def ins_pdf(self):
        v = self.need()
        if not v:
            return
        f, _ = QFileDialog.getOpenFileName(self, "Insert pages from", "", "PDF files (*.pdf)")
        if f:
            v.insert_from_pdf(f, v.current_page())

    def rotate_pages(self, deg):
        v = self.need()
        if v:
            v.rotate_pages(self.target_pages(), deg)

    def move_page(self, delta):
        v = self.need()
        if v:
            p = v.current_page()
            if v.move_page(p, delta):
                v.goto_page(p + delta)

    def extract(self):
        v = self.need()
        if not v:
            return
        cur = ", ".join(str(p + 1) for p in self.target_pages())
        txt, ok = QInputDialog.getText(self, APP_NAME, "Pages to extract into a new file (e.g. 2, 5-7):", text=cur)
        if not ok:
            return
        try:
            pages = parse_pages(txt, len(v.doc))
        except ValueError as ex:
            QMessageBox.warning(self, APP_NAME, str(ex))
            return
        dst, _ = QFileDialog.getSaveFileName(self, "Save extracted pages",
                                             str(Path(v.path).with_name(Path(v.path).stem + "_extract.pdf")), "PDF (*.pdf)")
        if not dst:
            return
        with pymupdf.open(stream=v.snapshot_bytes(), filetype="pdf") as src:
            out = pymupdf.open()
            for p in pages:
                out.insert_pdf(src, from_page=p, to_page=p)
            out.save(dst, garbage=3, deflate=True)
            out.close()
        self.statusBar().showMessage(f"Saved {dst}", 6000)

    def rotate_view(self, deg):
        v = self.need()
        if v:
            v.rot = (v.rot + deg) % 360
            v.apply_rotation()

    # ------------------------------------------------------------------
    # measuring
    # ------------------------------------------------------------------
    def _calibrate(self, idx, pts):
        v = self.sender()
        d = dialogs.CalibrateDialog(self, pts, v.unit)
        if d.exec() == QDialog.Accepted:
            mm_per_pt, unit, all_pages = d.result_scale()
            v.set_scale(idx, mm_per_pt, all_pages)
            v.set_unit(unit)
            self.unit_box.setCurrentText(unit)
            self._page_changed(v.current_page())
            self.statusBar().showMessage("Scale set. Use Length or Area to measure.", 6000)
        v.set_tool(None)

    def set_ratio(self):
        v = self.need()
        if not v:
            return
        d = dialogs.RatioDialog(self)
        while d.exec() == QDialog.Accepted:
            try:
                mm_per_pt, all_pages = d.result_scale()
            except ValueError as ex:
                QMessageBox.warning(self, APP_NAME, str(ex))
                continue
            v.set_scale(v.current_page(), mm_per_pt, all_pages)
            self._page_changed(v.current_page())
            break


def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("D&A")
    app.setStyle("Fusion")
    store = Store()
    import i18n
    i18n.install(app, store.get("lang", "en"))
    w = MainWindow(store)
    w.showMaximized()
    QTimer.singleShot(800, w.whats_new)
    QTimer.singleShot(5000, lambda: w.updater.check(silent=True))
    QTimer.singleShot(20000, prune_thumbs)
    for arg in sys.argv[1:]:
        if arg.lower().endswith(".pdf") and os.path.isfile(arg):
            w.open_path(arg)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
