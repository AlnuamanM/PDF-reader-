"""Small helpers shared by all modules: names, saved state, text/page utilities."""
import hashlib
import json
import os
import time
from pathlib import Path

from PySide6.QtCore import QStandardPaths

APP_NAME = "D&A PDF reader"

# Updates are published as GitHub releases in this PUBLIC repository (only the installer, no code).
UPDATE_REPO = "AlnuamanM/DA-PDF-Reader-releases"

# The program is free software under the GNU AGPL v3 (see LICENSE); this is where its source code lives.
SOURCE_URL = "https://github.com/AlnuamanM/PDF-reader-"
LICENSE_NAME = "GNU AGPL v3"


def is_store_install():
    """True when running as the Microsoft Store (MSIX) package. The Store then delivers updates,
    so the program must not download and run installers itself."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        length = ctypes.c_uint32(0)
        # returns APPMODEL_ERROR_NO_PACKAGE (15700) when the process has no package identity
        rc = ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), None)
        return rc != 15700
    except Exception:  # noqa: BLE001 - older Windows or no kernel32 export
        import sys
        return "\\windowsapps\\" in (sys.executable or "").lower()


# Shown once after the program was updated to this version.
WHATS_NEW = [
    "Password-protected PDFs keep their password when saved (before, saving removed it)",
    "Deleting or moving a line inside a part shared by several pages (like a title block) now changes this page only",
    "Delete layer no longer damages drawings whose parts are shared between pages",
    "Deleting or moving text on busy drawings is much faster (seconds instead of half a minute)",
    "Opening 'Select objects' on drawings with thousands of texts is faster",
    "Settings are saved safely, so a crash or power cut can't wipe them",
    "Small fixes and clean-up",
]

# Shown in Help > About and on the home page. Edit these lines to change the credits.
CREDITS = {
    "product": "D&A PDF Reader",
    "version": "3.15",
    "name_en": "Al-Nu’man Munther",
    "name_ar": "المهندس المعماري النعمان منذر",
    "title_en": "Architect | Project Manager | Software Developer",
    "title_ar": "مهندس معماري | مدير مشاريع | مطور برمجيات",
    "place_en": "Basra, Iraq",
    "phone": "+964 7851990339",
    "copyright": "© 2026 D&A. All Rights Reserved.",
    "about": "D&A PDF Reader is a software application developed by D&A for viewing and managing PDF documents.",
}


def app_data():
    p = Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation))
    p.mkdir(parents=True, exist_ok=True)
    return p


def sub_dir(name):
    p = app_data() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


_AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
_EN_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def convert_digits(text, mode="auto"):
    if mode == "arabic":
        return text.translate(_AR_DIGITS)
    if mode == "western":
        return text.translate(_EN_DIGITS)
    return text


def is_rtl(text):
    return any("֐" <= c <= "ࣿ" or "ﭐ" <= c <= "﻿" for c in text)


def parse_pages(text, n):
    """'2, 5-7' -> [1, 4, 5, 6]  (zero based). Raises ValueError on bad input."""
    out = set()
    for part in text.replace("،", ",").replace(" ", "").split(","):
        if not part:
            continue
        try:
            if "-" in part:
                a, b = (int(x) for x in part.split("-", 1))
                if a > b:
                    a, b = b, a
                nums = range(a, b + 1)
            else:
                nums = [int(part)]
        except ValueError:
            raise ValueError(f"Can't read '{part}'. Use numbers like 3 or 2,5-7")
        for p in nums:
            if p < 1 or p > n:
                raise ValueError(f"Page {p} is outside 1-{n}")
            out.add(p - 1)
    return sorted(out)


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def page_size_name(w_pt, h_pt):
    """'A1  594 × 841 mm' style description of a page size given in points."""
    w, h = sorted((w_pt * 25.4 / 72, h_pt * 25.4 / 72))
    names = {"A0": (841, 1189), "A1": (594, 841), "A2": (420, 594), "A3": (297, 420),
             "A4": (210, 297), "A5": (148, 210), "Letter": (216, 279), "Tabloid": (279, 432)}
    for name, (a, b) in names.items():
        if abs(w - a) <= 3 and abs(h - b) <= 3:
            return f"{name}  {w:.0f} × {h:.0f} mm"
    return f"{w:.0f} × {h:.0f} mm"


# --------------------------------------------------------------------------
# Saved state: per-file view state, recent files, folders to search, scales
# --------------------------------------------------------------------------
class Store:
    def __init__(self):
        self.path = app_data() / "state.json"
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self.data = {}
        self.data.setdefault("files", {})
        self.data.setdefault("recent", [])

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    # per-file view state (page, zoom, rotation, scales ...)
    def file_state(self, path):
        return self.data["files"].get(os.path.abspath(path), {})

    def set_file_state(self, path, state):
        files = self.data["files"]
        key = os.path.abspath(path)
        files.pop(key, None)
        files[key] = state
        while len(files) > 300:
            files.pop(next(iter(files)))

    # recent files
    def add_recent(self, path):
        path = os.path.abspath(path)
        rec = [r for r in self.data["recent"] if r["path"] != path]
        rec.insert(0, {"path": path, "time": time.time()})
        self.data["recent"] = rec[:40]

    def remove_recent(self, path):
        self.data["recent"] = [r for r in self.data["recent"] if r["path"] != os.path.abspath(path)]

    def recent(self, existing_only=True):
        return [r for r in self.data["recent"] if not existing_only or os.path.isfile(r["path"])]

    # folders used by the PDF file search on the Home page
    def search_folders(self):
        folders = self.data.get("search_folders")
        if folders is None:
            folders = []
            for loc in (QStandardPaths.DocumentsLocation, QStandardPaths.DesktopLocation,
                        QStandardPaths.DownloadLocation):
                p = QStandardPaths.writableLocation(loc)
                if p and os.path.isdir(p) and p not in folders:
                    folders.append(p)
        return folders

    def save(self):
        try:      # write a new file, then swap: a crash never leaves half a settings file
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:
            pass


def prune_thumbs(days=60):
    """Previews are made again when needed; old ones (of files changed or gone since) are removed."""
    limit = time.time() - days * 86400
    for f in sub_dir("thumbs").glob("*.png"):
        try:
            if f.stat().st_mtime < limit:
                f.unlink()
        except OSError:
            pass


def thumb_path(pdf_path):
    try:
        st = os.stat(pdf_path)
        key = f"{os.path.abspath(pdf_path)}|{st.st_mtime_ns}|{st.st_size}"
    except OSError:
        key = os.path.abspath(pdf_path)
    return sub_dir("thumbs") / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".png")
