"""Find the font file of an installed font family, so it can be embedded into the PDF."""
import os
import re
import subprocess
import sys

_cache = {}


def _norm(s):
    return re.sub(r"\s+", " ", s).strip().lower()


def _windows_table():
    table = {}
    try:
        import winreg
    except ImportError:
        return table
    fonts_dir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            key = winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts")
        except OSError:
            continue
        i = 0
        while True:
            try:
                name, val, _ = winreg.EnumValue(key, i)
            except OSError:
                break
            i += 1
            if "&" in name or not isinstance(val, str) or val.lower().endswith(".ttc"):
                continue
            name = re.sub(r"\s*\((TrueType|OpenType)\)\s*$", "", name)
            path = val if os.path.isabs(val) else os.path.join(fonts_dir, val)
            if os.path.isfile(path):
                table[_norm(name)] = path
    return table


def find_font_file(family, bold=False, italic=False):
    """Path of the .ttf/.otf for this family and style, or None."""
    key = (family, bold, italic)
    if key in _cache:
        return _cache[key]
    path = None
    if sys.platform.startswith("win"):
        if "_win" not in _cache:
            _cache["_win"] = _windows_table()
        t = _cache["_win"]
        suffixes = []
        if bold and italic:
            suffixes = [" bold italic", " bold oblique"]
        elif bold:
            suffixes = [" bold"]
        elif italic:
            suffixes = [" italic", " oblique"]
        for s in suffixes + [""]:
            path = t.get(_norm(family) + s)
            if path:
                break
    else:
        try:
            style = ("bold" if bold else "") + (":italic" if italic else "")
            out = subprocess.run(["fc-match", "-f", "%{file}|%{family}", f"{family}:{style}".rstrip(":")],
                                 capture_output=True, text=True, timeout=5).stdout
            f, _, fam = out.partition("|")
            if f and family.lower() in fam.lower() and f.lower().endswith((".ttf", ".otf")):
                path = f
        except Exception:
            path = None
    _cache[key] = path
    return path


def guess_family(pdf_font_name, installed, flags=0):
    """Map a font name from the PDF (e.g. 'ABCDEF+Arial-BoldMT') to an installed family, or None."""
    n = re.sub(r"^[A-Z]{6}\+", "", pdf_font_name or "")
    n = re.sub(r"(?i)[-,]?(bold|italic|oblique|regular|roman|mt|ps|psmt)", "", n)
    n = re.sub(r"[^A-Za-z0-9]", "", n).lower()
    if not n:
        return None
    best = None
    for fam in installed:
        k = re.sub(r"[^A-Za-z0-9]", "", fam).lower()
        if k == n:
            return fam
        if k and (k.startswith(n) or n.startswith(k)) and (best is None or len(k) > len(re.sub(r"[^A-Za-z0-9]", "", best))):
            best = fam
    return best
