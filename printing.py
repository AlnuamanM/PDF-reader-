"""Print center: printer settings, live preview and engineering print options
(print to scale, poster tiles, print area, N-up, plot stamp, watermark, save as PDF)."""
import datetime
import math
from dataclasses import dataclass, field

import pymupdf
from PySide6.QtCore import QMarginsF, QPointF, QRectF, QSizeF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPageLayout, QPageSize, QPainter, QPen
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QProgressDialog, QPushButton, QRadioButton, QScrollArea, QSpinBox, QVBoxLayout,
                               QWidget)

import engineering as eng
from util import APP_NAME, is_rtl, parse_pages

MM = 72 / 25.4            # points per millimetre
PAPERS = [("Same as the PDF page", None), ("A4", QPageSize.A4), ("A3", QPageSize.A3), ("A2", QPageSize.A2),
          ("A1", QPageSize.A1), ("A0", QPageSize.A0), ("Letter", QPageSize.Letter), ("Legal", QPageSize.Legal),
          ("Tabloid / Ledger", QPageSize.Tabloid)]
NUP = {1: (1, 1), 2: (1, 2), 4: (2, 2), 6: (2, 3), 9: (3, 3)}       # columns, rows on a portrait sheet
DEFAULTS = dict(printer="", copies=1, collate=True, duplex="none", gray=False, paper="A4", orient="auto",
                margin=5.0, range="all", pages="", subset="all", reverse=False, scale="fit", pct=100,
                ratio="1:100", poster=False, overlap=10.0, cutmarks=True, nup=1, annots=True, center=True,
                dpi=300, stamp=False, watermark="")


@dataclass
class Item:
    page: int
    clip: pymupdf.Rect          # part of the page (page coordinates as displayed, with the file's rotation)
    target: QRectF              # where it goes on the sheet (points)
    scale: float = 1.0


@dataclass
class Sheet:
    w: float
    h: float
    pa: QRectF                  # printable area
    items: list = field(default_factory=list)
    footer: str = ""
    glue: list = field(default_factory=list)      # overlap lines for posters: ("v"/"h", position)


def _paper_size(name):
    for label, pid in PAPERS:
        if label == name or (pid is not None and label.split(" ")[0] == name):
            if pid is None:
                return None
            s = QPageSize(pid).size(QPageSize.Point)
            return min(s.width(), s.height()), max(s.width(), s.height())
    s = QPageSize(QPageSize.A4).size(QPageSize.Point)
    return s.width(), s.height()


def _ratio_text(n):
    return f"1:{n:.0f}" if abs(n - round(n)) < 0.05 or n >= 20 else f"1:{n:.2f}"


def _paper_name(qsize):
    """Our paper name for a Qt page size (None if it is not one of ours)."""
    for label, pid in PAPERS:
        if pid is not None and QPageSize(pid).id() == qsize.id():
            return label
    return None


# Windows paper numbers (DMPAPER_*)
_DM_PAPER = {9: "A4", 8: "A3", 66: "A2", 1: "Letter", 5: "Legal", 3: "Tabloid / Ledger"}


def driver_preferences(printer_name, hwnd=0):
    """Show the printer driver's own preferences window (Windows only).
    Returns a dict of what was chosen, {} when cancelled, None when not possible here."""
    import sys
    if not sys.platform.startswith("win") or not printer_name:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        winspool = ctypes.WinDLL("winspool.drv")
        h = wintypes.HANDLE()
        if not winspool.OpenPrinterW(ctypes.c_wchar_p(printer_name), ctypes.byref(h), None):
            return None
        try:
            DocumentPropertiesW = winspool.DocumentPropertiesW
            DocumentPropertiesW.restype = ctypes.c_long
            size = DocumentPropertiesW(wintypes.HWND(hwnd), h, ctypes.c_wchar_p(printer_name), None, None, 0)
            if size <= 0:
                return None
            buf = ctypes.create_string_buffer(size)
            DocumentPropertiesW(wintypes.HWND(hwnd), h, ctypes.c_wchar_p(printer_name), buf, None, 2)  # DM_OUT_BUFFER
            r = DocumentPropertiesW(wintypes.HWND(hwnd), h, ctypes.c_wchar_p(printer_name), buf, buf, 2 | 4 | 8)
            if r != 1:       # IDOK
                return {}
            raw = buf.raw
            short = lambda off: int.from_bytes(raw[off:off + 2], "little", signed=True)
            # DEVMODEW: 64 bytes device name, then fixed fields
            return {"orientation": short(76), "paper": _DM_PAPER.get(short(78)), "copies": short(86),
                    "dpi": short(90), "color": short(92), "duplex": short(94)}
        finally:
            winspool.ClosePrinter(h)
    except Exception:
        return None


def plan(doc, job, src):
    """Turn the options into a list of sheets. The same plan drives the preview, the printer and Save as PDF."""
    n = len(doc)
    warn = []
    r = job["range"]
    if r == "current":
        pages = [src["cur"]]
    elif r == "pages":
        pages = parse_pages(job["pages"] or f"1-{n}", n)
    elif r in ("view", "area") and src.get(r):
        pages = [src[r][0]]
    else:
        pages = list(range(n))
    if job["subset"] == "odd":
        pages = [p for p in pages if p % 2 == 0]
    elif job["subset"] == "even":
        pages = [p for p in pages if p % 2 == 1]
    if job["reverse"]:
        pages = pages[::-1]

    def clip_of(i):
        if r in ("view", "area") and src.get(r) and src[r][0] == i:
            return pymupdf.Rect(src[r][1]) & doc[i].rect
        return doc[i].rect

    margin = 0.0 if job["paper"] == "Same as the PDF page" else job["margin"] * MM
    foot = 11.0 if job["stamp"] else 0.0
    date = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")
    name = src.get("name", "")
    sheets = []

    def make_sheet(W, H):
        pa = QRectF(margin, margin, W - 2 * margin, H - 2 * margin - foot)
        return Sheet(W, H, pa)

    def oriented(size, landscape):
        w, h = size
        return (h, w) if landscape else (w, h)

    nup = int(job["nup"])
    if nup > 1:
        size = _paper_size(job["paper"]) or _paper_size("A4")
        gap = 4 * MM
        for k in range(0, len(pages), nup):
            group = pages[k:k + nup]
            best = None
            for land in ((False, True) if job["orient"] == "auto" else ((job["orient"] == "landscape"),)):
                W, H = oriented(size, land)
                cols, rows = NUP[nup] if not land else NUP[nup][::-1]
                sh = make_sheet(W, H)
                cw = (sh.pa.width() - gap * (cols - 1)) / cols
                chh = (sh.pa.height() - gap * (rows - 1)) / rows
                c0 = clip_of(group[0])
                s0 = min(cw / c0.width, chh / c0.height)
                if best is None or s0 > best[0]:
                    best = (s0, sh, cols, rows, cw, chh)
            _, sh, cols, rows, cw, chh = best
            for j, p in enumerate(group):
                c = clip_of(p)
                s = min(cw / c.width, chh / c.height)
                col, row = j % cols, j // cols
                x = sh.pa.x() + col * (cw + gap) + (cw - c.width * s) / 2
                y = sh.pa.y() + row * (chh + gap) + (chh - c.height * s) / 2
                sh.items.append(Item(p, c, QRectF(x, y, c.width * s, c.height * s), s))
            span = f"{group[0] + 1}" if len(group) == 1 else f"{min(group) + 1}–{max(group) + 1}"
            sh.footer = f"{name}   |   Pages {span} of {n}   |   {date}"
            sheets.append(sh)
        return sheets, warn

    for p in pages:
        c = clip_of(p)
        cw, ch = c.width, c.height
        size = _paper_size(job["paper"])
        mm_per_pt = (src.get("scales") or {}).get(p)
        options = []
        lands = (False, True) if job["orient"] == "auto" else ((job["orient"] == "landscape"),)
        for land in lands:
            if size is None:                       # paper = the page itself
                W, H = cw, ch + foot
            else:
                W, H = oriented(size, land)
            sh = make_sheet(W, H)
            pw, ph = sh.pa.width(), sh.pa.height()
            fit = min(pw / cw, ph / ch)
            mode = job["scale"]
            if mode == "fit":
                s = fit
            elif mode == "shrink":
                s = min(1.0, fit)
            elif mode == "actual":
                s = 1.0
            elif mode == "custom":
                s = job["pct"] / 100.0
            else:  # to scale
                try:
                    a, _, b = job["ratio"].replace(" ", "").partition(":")
                    target = float(b) / float(a) if b else float(a)
                except ValueError:
                    target = 0
                if mm_per_pt and target > 0:
                    s = (mm_per_pt / eng.PT_MM) / target
                else:
                    s = fit
                    if not mm_per_pt:
                        msg = f"Page {p + 1} has no scale set (Measure → Set scale), so it was fitted to the paper."
                        if msg not in warn:
                            warn.append(msg)
            tiles = 1
            if job["poster"] and size is not None and (cw * s > pw + 0.5 or ch * s > ph + 0.5):
                ov = job["overlap"] * MM
                cols = max(1, math.ceil((cw * s - ov) / max(1.0, pw - ov)))
                rows = max(1, math.ceil((ch * s - ov) / max(1.0, ph - ov)))
                tiles = cols * rows
            # prefer: fewer sheets, then the bigger picture
            mismatch = 0 if (W > H) == (cw > ch) else 1
            options.append((tiles, -s if mode == "fit" else 0, mismatch, land, W, H, s))
            if size is None:
                break
        options.sort(key=lambda o: (o[0], o[1], o[2]))
        tiles, _, _, land, W, H, s = options[0]
        scale_txt = ""
        if mm_per_pt:
            scale_txt = "Printed scale " + _ratio_text((mm_per_pt / eng.PT_MM) / s)
        base = f"{name}   |   Page {p + 1} of {n}" + (f"   |   {scale_txt}" if scale_txt else "") + f"   |   {date}"
        if tiles == 1:
            sh = make_sheet(W, H)
            tw, th = cw * s, ch * s
            if job["center"]:
                x = sh.pa.x() + (sh.pa.width() - tw) / 2
                y = sh.pa.y() + (sh.pa.height() - th) / 2
            else:
                x, y = sh.pa.x(), sh.pa.y()
            sh.items.append(Item(p, c, QRectF(x, y, tw, th), s))
            sh.footer = base
            sheets.append(sh)
            continue
        # poster: split the page over several sheets with an overlap to glue them
        ov = job["overlap"] * MM
        probe = make_sheet(W, H)
        pw, ph = probe.pa.width(), probe.pa.height()
        CW, CH = cw * s, ch * s
        cols = max(1, math.ceil((CW - ov) / max(1.0, pw - ov)))
        rows = max(1, math.ceil((CH - ov) / max(1.0, ph - ov)))
        k = 0
        for row in range(rows):
            for col in range(cols):
                k += 1
                x0, y0 = col * (pw - ov), row * (ph - ov)
                x1, y1 = min(CW, x0 + pw), min(CH, y0 + ph)
                sh = make_sheet(W, H)
                clip = pymupdf.Rect(c.x0 + x0 / s, c.y0 + y0 / s, c.x0 + x1 / s, c.y0 + y1 / s)
                sh.items.append(Item(p, clip, QRectF(sh.pa.x(), sh.pa.y(), x1 - x0, y1 - y0), s))
                if job["cutmarks"]:
                    if col > 0:
                        sh.glue.append(("v", sh.pa.x() + ov))
                    if row > 0:
                        sh.glue.append(("h", sh.pa.y() + ov))
                sh.footer = base + f"   |   Tile row {row + 1}, column {col + 1}  ({k}/{rows * cols})"
                sheets.append(sh)
    return sheets, warn


# --------------------------------------------------------------------------
# drawing a sheet (preview and printer)
# --------------------------------------------------------------------------
class Renderer:
    def __init__(self, data, job):
        self.doc = pymupdf.open(stream=data, filetype="pdf")
        self.job = job
        self.dls = {}

    def dl(self, i):
        key = (i, bool(self.job["annots"]))
        if key not in self.dls:
            if len(self.dls) > 6:
                self.dls.clear()
            self.dls[key] = self.doc[i].get_displaylist(annots=bool(self.job["annots"]))
        return self.dls[key]

    def draw_item(self, p, it, dpi):
        clip, t = it.clip, it.target
        z = (t.width() / clip.width) * dpi / 72.0            # pixels per page point
        total_w = max(1, int(round(clip.width * z)))
        total_h = max(1, int(round(clip.height * z)))
        band = max(32, int(40_000_000 / total_w))           # keep each strip below ~40 MP
        gray = bool(self.job["gray"])
        st = t.width() / clip.width                          # sheet points per page point
        dl = self.dl(it.page)
        for py0 in range(0, total_h, band):
            py1 = min(total_h, py0 + band)
            c = pymupdf.Rect(clip.x0, clip.y0 + py0 / z, clip.x1, clip.y0 + py1 / z)
            pix = dl.get_pixmap(matrix=pymupdf.Matrix(z, z), clip=c, alpha=False,
                                colorspace=pymupdf.csGRAY if gray else pymupdf.csRGB)
            fmt = QImage.Format_Grayscale8 if gray else QImage.Format_RGB888
            img = QImage(pix.samples, pix.width, pix.height, pix.stride, fmt)
            p.drawImage(QRectF(t.x(), t.y() + py0 / z * st, t.width(), (py1 - py0) / z * st), img,
                        QRectF(0, 0, pix.width, pix.height))

    def paint_sheet(self, p, sh, dpi, preview=False):
        p.fillRect(QRectF(0, 0, sh.w, sh.h), Qt.white)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        for it in sh.items:
            p.save()
            p.setClipRect(sh.pa if self.job["paper"] != "Same as the PDF page" else QRectF(0, 0, sh.w, sh.h))
            self.draw_item(p, it, dpi)
            p.restore()
        p.setRenderHint(QPainter.Antialiasing)
        for kind, pos in sh.glue:                # glue / cut lines of poster tiles
            pen = QPen(QColor(120, 120, 120), 0.6, Qt.DashLine)
            p.setPen(pen)
            if kind == "v":
                p.drawLine(QPointF(pos, sh.pa.top()), QPointF(pos, sh.pa.bottom()))
            else:
                p.drawLine(QPointF(sh.pa.left(), pos), QPointF(sh.pa.right(), pos))
        if self.job["stamp"] and sh.footer:
            f = QFont("Arial")
            f.setPixelSize(7)              # pixel size follows the painter's point-based transform
            p.setFont(f)
            p.setPen(QColor(60, 60, 60))
            p.drawText(QRectF(sh.pa.left(), sh.h - (self.job["margin"] * MM if sh.pa.top() > 0 else 0) - 10,
                              sh.pa.width(), 10), Qt.AlignLeft | Qt.AlignVCenter, sh.footer)
        wm = (self.job.get("watermark") or "").strip()
        if wm:
            p.save()
            p.translate(sh.w / 2, sh.h / 2)
            p.rotate(-35)
            f = QFont("Arial")
            f.setBold(True)
            f.setPixelSize(int(max(20.0, math.hypot(sh.w, sh.h) / max(4, len(wm)) * 0.9)))
            p.setFont(f)
            p.setPen(QColor(200, 30, 30, 60))
            p.drawText(QRectF(-sh.w, -sh.h / 4, 2 * sh.w, sh.h / 2), Qt.AlignCenter, wm)
            p.restore()
        if preview:
            p.setPen(QPen(QColor(51, 144, 255, 160), 0.8, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(sh.pa)

    def close(self):
        self.doc.close()


def _layout_for(sh):
    w, h = min(sh.w, sh.h), max(sh.w, sh.h)
    size = QPageSize(QSizeF(w, h), QPageSize.Point, "", QPageSize.FuzzyMatch)
    orient = QPageLayout.Landscape if sh.w > sh.h + 0.5 else QPageLayout.Portrait
    return QPageLayout(size, orient, QMarginsF(0, 0, 0, 0))


def print_sheets(parent, printer, sheets, data, job, keep_driver=False):
    """Send the sheets to a QPrinter (a real printer or a PDF file). Returns True when finished."""
    rnd = Renderer(data, job)
    printer.setFullPage(True)
    if not keep_driver:
        printer.setPageLayout(_layout_for(sheets[0]))
    painter = QPainter()
    if not painter.begin(printer):
        rnd.close()
        QMessageBox.warning(parent, APP_NAME, "Could not start the printer.")
        return False
    prog = QProgressDialog("Printing…", "Cancel", 0, len(sheets), parent)
    prog.setWindowModality(Qt.WindowModal)
    prog.setMinimumDuration(300)
    ok = True
    try:
        for k, sh in enumerate(sheets):
            prog.setValue(k)
            QApplication.processEvents()
            if prog.wasCanceled():
                ok = False
                break
            if k > 0:
                if not keep_driver:
                    printer.setPageLayout(_layout_for(sh))
                printer.newPage()
            res = printer.resolution()
            painter.resetTransform()
            painter.scale(res / 72.0, res / 72.0)
            rnd.paint_sheet(painter, sh, min(job["dpi"], res))
    finally:
        painter.end()
        prog.setValue(len(sheets))
        rnd.close()
    return ok


def export_vector_pdf(sheets, data, job, path):
    """Save the print layout as a vector PDF (sharp at any zoom, small) - ideal for print shops and plotters."""
    src = pymupdf.open(stream=data, filetype="pdf")
    if job["annots"]:
        src.bake(annots=True, widgets=True)
    rot = [pg.rotation for pg in src]
    derot = [pg.derotation_matrix for pg in src]
    for pg in src:
        pg.set_rotation(0)
    out = pymupdf.open()
    font = pymupdf.Font("helv")
    for sh in sheets:
        pg = out.new_page(width=sh.w, height=sh.h)
        for it in sh.items:
            t = it.target
            r = pymupdf.Rect(t.x(), t.y(), t.x() + t.width(), t.y() + t.height())
            vis = r & pymupdf.Rect(sh.pa.x(), sh.pa.y(), sh.pa.right(), sh.pa.bottom()) \
                if job["paper"] != "Same as the PDF page" else r
            if vis.is_empty:
                continue
            # only the part that fits on the paper
            s = t.width() / it.clip.width
            c = pymupdf.Rect(it.clip.x0 + (vis.x0 - r.x0) / s, it.clip.y0 + (vis.y0 - r.y0) / s,
                             it.clip.x0 + (vis.x1 - r.x0) / s, it.clip.y0 + (vis.y1 - r.y0) / s)
            pg.show_pdf_page(vis, src, it.page, clip=c * derot[it.page], rotate=(360 - rot[it.page]) % 360)
        for kind, pos in sh.glue:
            if kind == "v":
                pg.draw_line((pos, sh.pa.top()), (pos, sh.pa.bottom()), color=(0.5, 0.5, 0.5), width=0.6, dashes="[3] 0")
            else:
                pg.draw_line((sh.pa.left(), pos), (sh.pa.right(), pos), color=(0.5, 0.5, 0.5), width=0.6, dashes="[3] 0")
        if job["stamp"] and sh.footer:
            y = sh.h - (job["margin"] * MM if sh.pa.top() > 0 else 0) - 10
            pg.insert_htmlbox(pymupdf.Rect(sh.pa.left(), y, sh.pa.right(), y + 11),
                              f"<p>{sh.footer.replace('&', '&amp;').replace('<', '&lt;')}</p>",
                              css="p{margin:0;font-size:6.5pt;color:#3c3c3c;font-family:sans-serif;white-space:nowrap}",
                              scale_low=0)
        wm = (job.get("watermark") or "").strip()
        if wm:
            size = max(20.0, math.hypot(sh.w, sh.h) / max(4, len(wm)) * 0.9)
            tw = pymupdf.TextWriter(pg.rect, opacity=0.25, color=(0.78, 0.12, 0.12))
            width = font.text_length(wm, fontsize=size)
            centre = pymupdf.Point(sh.w / 2, sh.h / 2)
            tw.append(centre - (width / 2, -size / 3), wm, font=font, fontsize=size)
            tw.write_text(pg, morph=(centre, pymupdf.Matrix(35)))
    out.save(path, garbage=3, deflate=True)
    out.close()
    src.close()


# --------------------------------------------------------------------------
# preview widget
# --------------------------------------------------------------------------
class Preview(QWidget):
    def __init__(self, dlg):
        super().__init__()
        self.dlg = dlg
        self.setMinimumSize(420, 420)
        self.cache = None

    def invalidate(self):
        self.cache = None
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#6E6A6A"))
        d = self.dlg
        if not d.sheets:
            p.setPen(Qt.white)
            p.drawText(self.rect(), Qt.AlignCenter, d.error or "Nothing to print")
            return
        sh = d.sheets[d.cur]
        f = min((self.width() - 30) / sh.w, (self.height() - 30) / sh.h)
        W, H = sh.w * f, sh.h * f
        x0, y0 = (self.width() - W) / 2, (self.height() - H) / 2
        dpr = self.devicePixelRatioF()
        key = (d.version, d.cur, int(W), int(H))
        if self.cache is None or self.cache[0] != key:
            img = QImage(max(1, int(W * dpr)), max(1, int(H * dpr)), QImage.Format_RGB32)
            img.fill(Qt.white)
            qp = QPainter(img)
            qp.scale(f * dpr, f * dpr)
            try:
                d.renderer.paint_sheet(qp, sh, min(150.0, 72 * f * dpr * 1.2), preview=True)
            finally:
                qp.end()
            img.setDevicePixelRatio(dpr)
            self.cache = (key, img)
        p.fillRect(QRectF(x0 + 4, y0 + 4, W, H), QColor(0, 0, 0, 70))
        p.drawImage(QPointF(x0, y0), self.cache[1])


# --------------------------------------------------------------------------
# the dialog
# --------------------------------------------------------------------------
class PrintCenter(QDialog):
    def __init__(self, parent, store, src, preset=None):
        super().__init__(parent)
        self.setWindowTitle("Print")
        self.resize(1180, 780)
        self.store, self.src = store, src
        self.job = dict(DEFAULTS)
        self.job.update({k: v for k, v in (store.get("print") or {}).items() if k in DEFAULTS})
        self.job.update({"range": "all", "pages": ""})
        if src.get("thumbs") and len(src["thumbs"]) > 1:
            self.job.update(range="pages", pages=", ".join(str(i + 1) for i in src["thumbs"]))
        self.job.update(preset or {})
        self.renderer = Renderer(src["data"], self.job)
        self.sheets, self.cur, self.version, self.error = [], 0, 0, ""
        self.sys_printer = None

        root = QHBoxLayout(self)
        side = QWidget()
        form = QVBoxLayout(side)
        form.setContentsMargins(4, 4, 8, 4)
        self._build_printer(form)
        self._build_pages(form)
        self._build_paper(form)
        self._build_scale(form)
        self._build_content(form)
        form.addStretch()
        sa = QScrollArea()
        sa.setWidget(side)
        sa.setWidgetResizable(True)
        sa.setFixedWidth(390)
        root.addWidget(sa)

        right = QVBoxLayout()
        self.preview = Preview(self)
        right.addWidget(self.preview, 1)
        nav = QHBoxLayout()
        self.b_prev, self.b_next = QPushButton("◀"), QPushButton("▶")
        self.b_prev.clicked.connect(lambda: self.go(-1))
        self.b_next.clicked.connect(lambda: self.go(1))
        self.lbl = QLabel("")
        nav.addWidget(self.b_prev)
        nav.addWidget(self.lbl, 1, Qt.AlignCenter)
        nav.addWidget(self.b_next)
        right.addLayout(nav)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        right.addWidget(self.info)
        btns = QHBoxLayout()
        self.b_pdf = QPushButton("Save as PDF…")
        self.b_pdf.setToolTip("Save exactly this print layout as a PDF (vector - sharp, for print shops / plotters)")
        self.b_pdf.clicked.connect(self.save_pdf)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.b_print = QPushButton("  Print  ")
        self.b_print.setObjectName("primary")
        self.b_print.setDefault(True)
        self.b_print.clicked.connect(self.do_print)
        btns.addWidget(self.b_pdf)
        self.b_quick = QPushButton("Quick print (Windows)…")
        self.b_quick.setToolTip("Print with the normal Windows print window, pages fitted to the paper")
        self.b_quick.clicked.connect(self.quick_print)
        btns.addWidget(self.b_quick)
        btns.addStretch()
        btns.addWidget(cancel)
        btns.addWidget(self.b_print)
        right.addLayout(btns)
        root.addLayout(right, 1)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.replan)
        self._load_controls()
        self.replan()

    # ---------------- controls ----------------
    def _group(self, form, title):
        g = QGroupBox(title)
        lay = QFormLayout(g)
        lay.setLabelAlignment(Qt.AlignLeft)
        form.addWidget(g)
        return lay

    def _build_printer(self, form):
        lay = self._group(form, "Printer")
        self.printer = QComboBox()
        names = QPrinterInfo.availablePrinterNames()
        self.printer.addItems(names or ["(no printer found – use Save as PDF)"])
        self.printer.setEnabled(bool(names))
        prefs = QPushButton("Printer preferences…")
        prefs.setToolTip("The printer's own settings window (paper, tray, quality, colour, both sides …)")
        prefs.clicked.connect(self.driver_prefs)
        props = QPushButton("Windows print window…")
        props.setToolTip("Choose the printer and its settings in the normal Windows print window")
        props.clicked.connect(self.printer_props)
        lay.addRow(self.printer)
        row0 = QHBoxLayout()
        row0.addWidget(prefs)
        row0.addWidget(props)
        lay.addRow(row0)
        self.drv_note = QLabel("")
        self.drv_note.setWordWrap(True)
        self.drv_note.setStyleSheet("color: #1E8E3E;")
        lay.addRow(self.drv_note)
        self.copies = QSpinBox()
        self.copies.setRange(1, 999)
        self.collate = QCheckBox("Collate")
        row = QHBoxLayout()
        row.addWidget(self.copies)
        row.addWidget(self.collate)
        lay.addRow("Copies", row)
        self.duplex = QComboBox()
        self.duplex.addItem("One side", "none")
        self.duplex.addItem("Both sides – long edge", "long")
        self.duplex.addItem("Both sides – short edge", "short")
        lay.addRow("Sides", self.duplex)
        self.color = QComboBox()
        self.color.addItem("Colour", False)
        self.color.addItem("Black & white", True)
        lay.addRow("Colour", self.color)

    def _build_pages(self, form):
        lay = self._group(form, "Pages")
        self.range = QComboBox()
        self.range.addItem("All pages", "all")
        self.range.addItem(f"Current page ({self.src['cur'] + 1})", "current")
        self.range.addItem("Pages…", "pages")
        if self.src.get("view"):
            self.range.addItem("What is on screen now", "view")
        if self.src.get("area"):
            self.range.addItem("Selected area", "area")
        self.pages = QLineEdit()
        self.pages.setPlaceholderText("e.g. 1-3, 7, 10-12")
        lay.addRow(self.range)
        lay.addRow("Pages", self.pages)
        self.subset = QComboBox()
        self.subset.addItem("All in range", "all")
        self.subset.addItem("Odd pages only", "odd")
        self.subset.addItem("Even pages only", "even")
        lay.addRow("Print", self.subset)
        self.reverse = QCheckBox("Reverse order")
        lay.addRow(self.reverse)

    def _build_paper(self, form):
        lay = self._group(form, "Paper")
        self.paper = QComboBox()
        for label, _ in PAPERS:
            self.paper.addItem(label)
        self.orient = QComboBox()
        self.orient.addItem("Automatic", "auto")
        self.orient.addItem("Portrait", "portrait")
        self.orient.addItem("Landscape", "landscape")
        self.margin = QDoubleSpinBox()
        self.margin.setRange(0, 40)
        self.margin.setSuffix(" mm")
        self.margin.setDecimals(1)
        lay.addRow("Size", self.paper)
        lay.addRow("Orientation", self.orient)
        lay.addRow("Margins", self.margin)

    def _build_scale(self, form):
        lay = self._group(form, "Size and scale")
        self.sg = QButtonGroup(self)
        self.rb = {}
        for key, text in (("fit", "Fit to paper"), ("shrink", "Shrink large pages only"),
                          ("actual", "Actual size (100 %)"), ("custom", "Custom"), ("toscale", "To drawing scale")):
            rb = QRadioButton(text)
            self.sg.addButton(rb)
            self.rb[key] = rb
        self.pct = QSpinBox()
        self.pct.setRange(5, 1000)
        self.pct.setSuffix(" %")
        self.ratio = QComboBox()
        self.ratio.setEditable(True)
        self.ratio.addItems([f"1:{r}" for r in eng.RATIOS])
        self.ratio.setToolTip("Print the drawing at this scale. The page scale must be set first (Measure → Set scale / Calibrate).")
        for key in ("fit", "shrink", "actual"):
            lay.addRow(self.rb[key])
        lay.addRow(self.rb["custom"], self.pct)
        lay.addRow(self.rb["toscale"], self.ratio)
        has_scale = any(v for v in (self.src.get("scales") or {}).values())
        self.rb["toscale"].setEnabled(has_scale)
        if not has_scale:
            self.rb["toscale"].setToolTip("Set the drawing scale first: Measure → Set scale or Calibrate.")
        self.center = QCheckBox("Centre on the paper")
        lay.addRow(self.center)
        self.poster = QCheckBox("Poster: split large drawings over several sheets")
        self.overlap = QDoubleSpinBox()
        self.overlap.setRange(0, 50)
        self.overlap.setSuffix(" mm overlap")
        self.cutmarks = QCheckBox("Glue / cut lines")
        lay.addRow(self.poster)
        row = QHBoxLayout()
        row.addWidget(self.overlap)
        row.addWidget(self.cutmarks)
        lay.addRow(row)
        self.nup = QComboBox()
        for k in NUP:
            self.nup.addItem("1 page per sheet" if k == 1 else f"{k} pages per sheet", k)
        lay.addRow("Layout", self.nup)

    def _build_content(self, form):
        lay = self._group(form, "Content and quality")
        self.annots = QCheckBox("Print markups, comments and measurements")
        lay.addRow(self.annots)
        self.dpi = QComboBox()
        self.dpi.addItem("Draft (150 dpi)", 150)
        self.dpi.addItem("Normal (300 dpi)", 300)
        self.dpi.addItem("High (600 dpi)", 600)
        lay.addRow("Quality", self.dpi)
        self.stamp = QCheckBox("Plot stamp: file name, page, scale, date")
        lay.addRow(self.stamp)
        self.watermark = QLineEdit()
        self.watermark.setPlaceholderText("e.g. COPY, DRAFT, FOR REVIEW")
        lay.addRow("Watermark", self.watermark)

    def _load_controls(self):
        j = self.job
        if j["printer"] and j["printer"] in QPrinterInfo.availablePrinterNames():
            self.printer.setCurrentText(j["printer"])
        elif QPrinterInfo.defaultPrinterName():
            self.printer.setCurrentText(QPrinterInfo.defaultPrinterName())
        self.copies.setValue(j["copies"])
        self.collate.setChecked(j["collate"])
        self.duplex.setCurrentIndex(max(0, self.duplex.findData(j["duplex"])))
        self.color.setCurrentIndex(1 if j["gray"] else 0)
        self.range.setCurrentIndex(max(0, self.range.findData(j["range"])))
        self.pages.setText(j["pages"])
        self.subset.setCurrentIndex(max(0, self.subset.findData(j["subset"])))
        self.reverse.setChecked(j["reverse"])
        self.paper.setCurrentText(j["paper"])
        self.orient.setCurrentIndex(max(0, self.orient.findData(j["orient"])))
        self.margin.setValue(j["margin"])
        rb = self.rb.get(j["scale"]) or self.rb["fit"]
        if not rb.isEnabled():
            rb = self.rb["fit"]
        rb.setChecked(True)
        self.pct.setValue(int(j["pct"]))
        self.ratio.setCurrentText(j["ratio"])
        self.center.setChecked(j["center"])
        self.poster.setChecked(j["poster"])
        self.overlap.setValue(j["overlap"])
        self.cutmarks.setChecked(j["cutmarks"])
        self.nup.setCurrentIndex(max(0, self.nup.findData(j["nup"])))
        self.annots.setChecked(j["annots"])
        self.dpi.setCurrentIndex(max(0, self.dpi.findData(j["dpi"])))
        self.stamp.setChecked(j["stamp"])
        self.watermark.setText(j["watermark"])
        for w in (self.copies, self.pct, self.margin, self.overlap):
            w.valueChanged.connect(self.changed)
        for w in (self.collate, self.reverse, self.center, self.poster, self.cutmarks, self.annots, self.stamp):
            w.toggled.connect(self.changed)
        for w in (self.duplex, self.color, self.range, self.subset, self.paper, self.orient, self.nup, self.dpi):
            w.currentIndexChanged.connect(self.changed)
        for w in (self.pages, self.watermark):
            w.textChanged.connect(self.changed)
        self.ratio.currentTextChanged.connect(self.changed)
        self.sg.buttonToggled.connect(self.changed)
        self.printer.currentIndexChanged.connect(self.changed)
        self.printer.currentIndexChanged.connect(self._printer_changed)
        self._enable()

    def _read(self):
        j = self.job
        j["printer"] = self.printer.currentText() if self.printer.isEnabled() else ""
        j["copies"] = self.copies.value()
        j["collate"] = self.collate.isChecked()
        j["duplex"] = self.duplex.currentData()
        j["gray"] = bool(self.color.currentData())
        j["range"] = self.range.currentData()
        j["pages"] = self.pages.text()
        j["subset"] = self.subset.currentData()
        j["reverse"] = self.reverse.isChecked()
        j["paper"] = self.paper.currentText()
        j["orient"] = self.orient.currentData()
        j["margin"] = self.margin.value()
        j["scale"] = next(k for k, rb in self.rb.items() if rb.isChecked()) if self.sg.checkedButton() else "fit"
        j["pct"] = self.pct.value()
        j["ratio"] = self.ratio.currentText()
        j["center"] = self.center.isChecked()
        j["poster"] = self.poster.isChecked()
        j["overlap"] = self.overlap.value()
        j["cutmarks"] = self.cutmarks.isChecked()
        j["nup"] = int(self.nup.currentData())
        j["annots"] = self.annots.isChecked()
        j["dpi"] = int(self.dpi.currentData())
        j["stamp"] = self.stamp.isChecked()
        j["watermark"] = self.watermark.text()

    def _enable(self):
        nup = int(self.nup.currentData()) > 1
        same = self.paper.currentText() == "Same as the PDF page"
        for rb in self.rb.values():
            rb.setEnabled(not nup and (rb is not self.rb["toscale"] or
                                       any(v for v in (self.src.get("scales") or {}).values())))
        self.pct.setEnabled(self.rb["custom"].isChecked() and not nup)
        self.ratio.setEnabled(self.rb["toscale"].isChecked() and not nup)
        self.poster.setEnabled(not nup and not same)
        self.overlap.setEnabled(self.poster.isChecked() and self.poster.isEnabled())
        self.cutmarks.setEnabled(self.overlap.isEnabled())
        self.pages.setEnabled(self.range.currentData() == "pages")
        self.margin.setEnabled(not same)
        self.collate.setEnabled(self.copies.value() > 1)

    def changed(self, *_):
        self._enable()
        self.timer.start(200)

    def replan(self):
        self._read()
        self.renderer.job = self.job
        self.renderer.dls.clear()
        self.error = ""
        try:
            self.sheets, warn = plan(self.renderer.doc, self.job, self.src)
        except ValueError as ex:
            self.sheets, warn, self.error = [], [], str(ex)
        self.version += 1
        self.cur = min(self.cur, max(0, len(self.sheets) - 1))
        n = len(self.sheets)
        self.lbl.setText(f"Sheet {self.cur + 1} of {n}" if n else "")
        info = []
        if n:
            sh = self.sheets[self.cur]
            pages = sorted({it.page for s in self.sheets for it in s.items})
            info.append(f"{len(pages)} page(s) on {n} sheet(s) × {self.job['copies']} copy(ies)."
                        f"  Sheet: {sh.w / MM:.0f} × {sh.h / MM:.0f} mm.")
            sc = (self.src.get("scales") or {}).get(sh.items[0].page) if sh.items else None
            if sc and sh.items:
                info.append("Printed scale of this sheet: " + _ratio_text((sc / eng.PT_MM) / sh.items[0].scale))
            elif sh.items:
                info.append(f"Size on paper: {sh.items[0].scale * 100:.0f} %")
        info += warn
        self.info.setText("\n".join(info))
        self.b_print.setEnabled(bool(n) and self.printer.isEnabled())
        self.b_pdf.setEnabled(bool(n))
        self.b_prev.setEnabled(self.cur > 0)
        self.b_next.setEnabled(self.cur < n - 1)
        self.preview.invalidate()

    def go(self, d):
        self.cur = max(0, min(len(self.sheets) - 1, self.cur + d))
        self.replan()

    # ---------------- actions ----------------
    def _remember(self):
        keep = {k: v for k, v in self.job.items() if k not in ("range", "pages")}
        self.store.set("print", keep)
        self.store.save()

    def _printer_changed(self, *_):
        if not getattr(self, "_sync", False):
            self.sys_printer = None
            self.drv_note.setText("")

    def _printer(self):
        pr = self.sys_printer or QPrinter(QPrinter.HighResolution)
        if not self.sys_printer:
            pr.setPrinterName(self.job["printer"])
        pr.setDocName(self.src.get("name", APP_NAME))
        pr.setCopyCount(self.job["copies"])
        pr.setCollateCopies(self.job["collate"])
        pr.setDuplex({"none": QPrinter.DuplexNone, "long": QPrinter.DuplexLongSide,
                      "short": QPrinter.DuplexShortSide}[self.job["duplex"]])
        pr.setColorMode(QPrinter.GrayScale if self.job["gray"] else QPrinter.Color)
        return pr

    def printer_props(self):
        """Windows print window: the printer keeps every setting made there (also the driver's own ones)."""
        pr = QPrinter(QPrinter.HighResolution)
        pr.setPrinterName(self.printer.currentText())
        d = QPrintDialog(pr, self)
        d.setOption(QPrintDialog.PrintToFile, False)
        if d.exec() == QDialog.Accepted:
            self.sys_printer = pr
            self._take_from_printer(pr)
            self.drv_note.setText("Using the settings from the Windows print window.")

    def _take_from_printer(self, pr):
        """Show the printer's settings in this window (paper, orientation, both sides, colour, copies)."""
        self._sync = True
        try:
            if pr.printerName():
                self.printer.setCurrentText(pr.printerName())
            self.copies.setValue(max(1, pr.copyCount()))
            self.duplex.setCurrentIndex({QPrinter.DuplexLongSide: 1, QPrinter.DuplexShortSide: 2}.get(pr.duplex(), 0))
            self.color.setCurrentIndex(1 if pr.colorMode() == QPrinter.GrayScale else 0)
            size = pr.pageLayout().pageSize()
            name = _paper_name(size)
            if name:
                self.paper.setCurrentText(name)
            self.orient.setCurrentIndex(2 if pr.pageLayout().orientation() == QPageLayout.Landscape else 1)
        finally:
            self._sync = False
        self.changed()

    def driver_prefs(self):
        """Open the printer driver's own preferences window (Windows) and use what was chosen there."""
        name = self.printer.currentText()
        res = driver_preferences(name, int(self.winId()))
        if res is None:
            self.printer_props()       # not on Windows / not possible: use the print window instead
            return
        if not res:
            return
        self._sync = True
        try:
            if "copies" in res:
                self.copies.setValue(max(1, res["copies"]))
            if "duplex" in res:
                self.duplex.setCurrentIndex({1: 0, 2: 1, 3: 2}.get(res["duplex"], 0))
            if "color" in res:
                self.color.setCurrentIndex(1 if res["color"] == 1 else 0)
            if res.get("paper"):
                self.paper.setCurrentText(res["paper"])
            if "orientation" in res:
                self.orient.setCurrentIndex(2 if res["orientation"] == 2 else 1)
            if res.get("dpi") and res["dpi"] > 0:
                q = 150 if res["dpi"] <= 200 else 600 if res["dpi"] >= 600 else 300
                self.dpi.setCurrentIndex(max(0, self.dpi.findData(q)))
        finally:
            self._sync = False
        self.sys_printer = None
        self.drv_note.setText("Printer preferences applied: " + ", ".join(
            x for x in (res.get("paper"), {1: "portrait", 2: "landscape"}.get(res.get("orientation")),
                        {2: "both sides", 3: "both sides (short edge)"}.get(res.get("duplex")),
                        "black & white" if res.get("color") == 1 else None) if x))
        self.changed()

    def quick_print(self):
        """Print with the Windows print window only: every page fitted to the paper chosen there."""
        self._read()
        pr = QPrinter(QPrinter.HighResolution)
        pr.setPrinterName(self.printer.currentText())
        pr.setDocName(self.src.get("name", APP_NAME))
        d = QPrintDialog(pr, self)
        d.setOption(QPrintDialog.PrintToFile, False)
        if d.exec() != QDialog.Accepted:
            return
        job = dict(self.job)
        job.update(paper=_paper_name(pr.pageLayout().pageSize()) or "A4", scale="fit", poster=False, nup=1,
                   orient="auto", range="all")
        fr, to = pr.fromPage(), pr.toPage()
        if fr > 0 and to >= fr:
            job.update(range="pages", pages=f"{fr}-{to}")
        sheets, _ = plan(self.renderer.doc, job, self.src)
        if sheets and print_sheets(self, pr, sheets, self.src["data"], job, keep_driver=True):
            self.accept()

    def do_print(self):
        self._read()
        if not self.sheets:
            return
        self._remember()
        if print_sheets(self, self._printer(), self.sheets, self.src["data"], self.job):
            self.accept()

    def save_pdf(self):
        self._read()
        if not self.sheets:
            return
        base = (self.src.get("path") or "print").rsplit(".", 1)[0] + "_print.pdf"
        path, _ = QFileDialog.getSaveFileName(self, "Save print layout as PDF", base, "PDF (*.pdf)")
        if not path:
            return
        self._remember()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            wm = (self.job.get("watermark") or "").strip()
            if self.job["gray"] or is_rtl(wm):
                pr = QPrinter(QPrinter.HighResolution)
                pr.setOutputFormat(QPrinter.PdfFormat)
                pr.setOutputFileName(path)
                print_sheets(self, pr, self.sheets, self.src["data"], self.job)
            else:
                export_vector_pdf(self.sheets, self.src["data"], self.job, path)
        finally:
            QApplication.restoreOverrideCursor()
        QMessageBox.information(self, APP_NAME, f"Saved:\n{path}")

    def done(self, r):
        self.renderer.close()
        super().done(r)
