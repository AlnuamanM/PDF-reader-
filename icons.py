"""Tiny vector icon set drawn with QPainter (no image files needed, follows the theme colours).
Each icon is a list of shapes on a 24 x 24 grid:
  ("p", "M x y L x y C x1 y1 x2 y2 x y Z", style)   path
  ("r", x, y, w, h, radius, style)                  rounded rectangle
  ("e", cx, cy, rx, ry, style)                      ellipse
style: s = stroke ink, a = stroke accent, f = fill ink, fa = fill accent"""
import re

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

PAGE = "M6 3 L14 3 L18 7 L18 21 L6 21 Z"

ICONS = {
    "open": [("p", "M3 6 L9 6 L11 8 L21 8 L21 19 L3 19 Z", "s"), ("p", "M3 12 L21 12", "a")],
    "recent": [("e", 12, 12, 9, 9, "s"), ("p", "M12 7 L12 12 L16 14", "a")],
    "save": [("p", "M4 4 L17 4 L20 7 L20 20 L4 20 Z", "s"), ("r", 7, 4, 8, 5, 0, "s"), ("r", 7, 13, 10, 7, 0, "a")],
    "saveas": [("p", "M3 4 L15 4 L18 7 L18 19 L3 19 Z", "s"), ("r", 6, 4, 7, 4, 0, "s"),
               ("p", "M17 14 L23 14 M20 11 L20 17", "a")],
    "print": [("r", 6, 3, 12, 5, 0, "s"), ("r", 3, 8, 18, 9, 2, "s"), ("r", 7, 14, 10, 7, 0, "a")],
    "print_page": [("r", 3, 8, 18, 9, 2, "s"), ("p", "M8 3 L14 3 L16 5 L16 8 M8 3 L8 8", "s"), ("p", "M9 13 L15 13 M9 16 L13 16", "a")],
    "print_view": [("r", 3, 4, 18, 12, 1, "s"), ("p", "M8 20 L16 20 M12 16 L12 20", "s"), ("r", 7, 7, 10, 6, 0, "a")],
    "print_area": [("p", "M4 8 L4 4 L8 4 M16 4 L20 4 L20 8 M20 16 L20 20 L16 20 M8 20 L4 20 L4 16", "s"),
                   ("r", 8, 8, 8, 8, 0, "a")],
    "poster": [("r", 3, 3, 8, 8, 0, "s"), ("r", 13, 3, 8, 8, 0, "s"), ("r", 3, 13, 8, 8, 0, "s"),
               ("r", 13, 13, 8, 8, 0, "a")],
    "to_scale": [("r", 3, 9, 18, 7, 1, "s"), ("p", "M7 9 L7 12 M11 9 L11 13 M15 9 L15 12", "s"),
                 ("p", "M6 20 L18 20 M6 18 L6 22 M18 18 L18 22", "a")],
    "table": [("r", 3, 4, 18, 16, 1, "s"), ("p", "M3 9 L21 9 M3 14.5 L21 14.5 M9 4 L9 20 M15 4 L15 20", "s"),
              ("r", 3, 4, 18, 5, 1, "a")],
    "lang": [("e", 12, 12, 9, 9, "s"), ("p", "M3 12 L21 12 M12 3 C8 7 8 17 12 21 M12 3 C16 7 16 17 12 21", "s"),
             ("p", "M5 7 L19 7 M5 17 L19 17", "a")],
    "images_pdf": [("r", 2, 5, 12, 10, 1, "s"), ("p", "M3 13 L7 9 L10 12 L12 10 L14 12", "s"),
                   ("p", "M15 10 L19 10 L22 13 L22 21 L15 21 Z", "a"), ("p", "M10 18 L13 18 M12 16.5 L13.5 18 L12 19.5", "s")],
    "stamp_round": [("e", 12, 12, 9, 9, "s"), ("e", 12, 12, 5.5, 5.5, "a"), ("p", "M10 12 L14 12", "s")],
    "compare": [("r", 3, 3, 12, 14, 1, "s"), ("r", 9, 7, 12, 14, 1, "a")],
    "count": [("e", 7, 7, 3, 3, "fa"), ("e", 17, 7, 3, 3, "fa"), ("e", 7, 17, 3, 3, "fa"), ("p", "M14 17 L20 17 M17 14 L17 20", "s")],
    "word": [("p", PAGE, "s"), ("p", "M14 3 L14 7 L18 7", "s"), ("p", "M8 11 L9.5 17 L12 12 L14.5 17 L16 11", "a")],
    "images": [("r", 3, 5, 18, 14, 2, "s"), ("e", 8.5, 10, 1.8, 1.8, "a"), ("p", "M3 17 L9 12 L13 16 L16 13 L21 18", "s")],
    "text_extract": [("p", "M5 6 L19 6 M5 10 L19 10 M5 14 L14 14 M5 18 L11 18", "s"), ("p", "M17 15 L21 19 M21 15 L17 19", "a")],
    "props": [("e", 12, 12, 9, 9, "s"), ("p", "M12 11 L12 17", "a"), ("e", 12, 7.8, 1, 1, "fa")],
    "close": [("p", "M6 6 L18 18 M18 6 L6 18", "s")],
    "exit": [("p", "M10 4 L4 4 L4 20 L10 20", "s"), ("p", "M9 12 L20 12 M16 8 L20 12 L16 16", "a")],
    "home": [("p", "M3 12 L12 4 L21 12", "s"), ("p", "M6 11 L6 20 L18 20 L18 11", "s"), ("r", 10, 14, 4, 6, 0, "a")],
    "undo": [("p", "M9 7 L4 12 L9 17", "s"), ("p", "M4 12 L14 12 C18.5 12 20 15 20 18", "a")],
    "redo": [("p", "M15 7 L20 12 L15 17", "s"), ("p", "M20 12 L10 12 C5.5 12 4 15 4 18", "a")],
    "hand": [("p", "M7 12 L7 7 M10 12 L10 5 M13 12 L13 6 M16 12 L16 8", "s"),
             ("p", "M7 12 C7 18 10 20 12 20 C16 20 18 17 18 12 L18 11", "a")],
    "objects": [("p", "M5 3 L5 16 L8.5 12.5 L11 18 L13 17 L10.5 11.5 L15 11.5 Z", "s"),
                ("p", "M14 14 L21 14 L21 21 L14 21 Z", "a")],
    "select": [("p", "M9 4 L15 4 M12 4 L12 20 M9 20 L15 20", "a")],
    "zoom_in": [("e", 10.5, 10.5, 6.5, 6.5, "s"), ("p", "M15.5 15.5 L21 21", "s"), ("p", "M7.5 10.5 L13.5 10.5 M10.5 7.5 L10.5 13.5", "a")],
    "zoom_out": [("e", 10.5, 10.5, 6.5, 6.5, "s"), ("p", "M15.5 15.5 L21 21", "s"), ("p", "M7.5 10.5 L13.5 10.5", "a")],
    "fit_width": [("r", 5, 4, 14, 16, 1, "s"), ("p", "M2 12 L22 12 M5 9 L2 12 L5 15 M19 9 L22 12 L19 15", "a")],
    "fit_page": [("r", 7, 5, 10, 14, 1, "s"), ("p", "M3 8 L3 3 L8 3 M21 8 L21 3 L16 3 M3 16 L3 21 L8 21 M21 16 L21 21 L16 21", "a")],
    "actual": [("r", 3, 6, 18, 12, 2, "s"), ("p", "M8 15 L8 9 L6.5 10.5 M12 9 L12 15 M16 9 L16 15", "a")],
    "rotate": [("p", "M19 12 C19 16 16 19 12 19 C8 19 5 16 5 12 C5 8 8 5 12 5 L15 5", "s"), ("p", "M12 2 L15 5 L12 8", "a")],
    "night": [("p", "M20 14 C17 15 13 13 12 9 C11 6 12 4 14 3 C8 3 4 7 4 12 C4 17 8 21 13 21 C17 21 19.5 18 20 14 Z", "s")],
    "fullscreen": [("p", "M4 9 L4 4 L9 4 M15 4 L20 4 L20 9 M20 15 L20 20 L15 20 M9 20 L4 20 L4 15", "s")],
    "find": [("e", 10, 10, 6, 6, "s"), ("p", "M14.5 14.5 L20 20", "a")],
    "copy": [("r", 8, 8, 12, 12, 2, "s"), ("p", "M16 8 L16 5 L5 5 L5 16 L8 16", "a")],
    "edit_text": [("p", "M4 5 L14 5 M9 5 L9 17", "s"), ("p", "M13 20 L14 16 L20 10 L22 12 L16 18 Z", "a")],
    "add_text": [("p", "M4 19 L9 6 L14 19 M6 15 L12 15", "s"), ("p", "M18 7 L18 13 M15 10 L21 10", "a")],
    "erase": [("p", "M5 15 L13 6 L20 12 L14 19 L9 19 Z", "s"), ("p", "M9 11 L16 16", "a")],
    "redact": [("r", 3, 9, 18, 7, 1, "f"), ("p", "M4 5 L12 5", "a")],
    "image": [("r", 3, 5, 18, 14, 2, "s"), ("e", 8.5, 10, 1.8, 1.8, "a"), ("p", "M3 17 L9 12 L13 16 L16 13 L21 18", "s")],
    "paste_image": [("r", 5, 4, 14, 17, 2, "s"), ("r", 9, 2, 6, 4, 1, "s"), ("r", 8, 10, 8, 7, 0, "a")],
    "bookmark": [("p", "M7 3 L17 3 L17 21 L12 16 L7 21 Z", "s")],
    "highlight": [("p", "M5 17 L14 8 L18 12 L9 21 L4 21 Z", "s"), ("p", "M12 10 L16 14", "a"), ("p", "M12 21 L21 21", "a")],
    "hlnote": [("p", "M4 14 L11 7 L15 11 L8 18 L3 18 Z", "s"), ("p", "M12 21 L21 21", "a"), ("p", "M15 3 L21 3 L21 9 L18 9 L15 12 Z", "a")],
    "underline": [("p", "M7 4 L7 12 C7 15 9 17 12 17 C15 17 17 15 17 12 L17 4", "s"), ("p", "M5 21 L19 21", "a")],
    "strike": [("p", "M4 12 L20 12", "a"), ("p", "M16 7 C16 5 14 4 12 4 C9 4 8 5.5 8 7.5 M16 14.5 C16 17 14 19 11.5 19 C9 19 7 18 7 16", "s")],
    "note": [("p", "M4 4 L20 4 L20 15 L14 21 L4 21 Z", "s"), ("p", "M14 21 L14 15 L20 15", "a")],
    "pen": [("p", "M4 20 L5 15 L16 4 L20 8 L9 19 Z", "s"), ("p", "M14 6 L18 10", "a")],
    "pen_hl": [("p", "M4 17 C7 9 10 20 13 12 C15 8 17 9 20 5", "a"), ("p", "M3 21 L21 21", "s")],
    "line": [("p", "M5 19 L19 5", "s"), ("e", 5, 19, 1.8, 1.8, "fa"), ("e", 19, 5, 1.8, 1.8, "fa")],
    "arrow": [("p", "M5 19 L19 5", "s"), ("p", "M10 5 L19 5 L19 14", "a")],
    "rect": [("r", 4, 6, 16, 12, 1, "s")],
    "cloud": [("p", "M6 17 C3 17 3 13 5.5 12.5 C4.5 9 8.5 7.5 10 9.5 C11 6 16 6 16.5 9.5 C19.5 9 21 12.5 19 14 "
                    "C21 16.5 18.5 18.5 16.5 17 C15 19.5 11 19.5 10 17 Z", "a")],
    "review": [("r", 3, 6, 18, 12, 2, "s"), ("p", "M7 12 L10.5 15 L17 9", "a")],
    "dxf": [("p", PAGE, "s"), ("p", "M8 17 L8 12 L13 12 M8 12 L12 8 M16 8 L16 17", "a")],
    "xlsx": [("r", 4, 4, 16, 16, 2, "s"), ("p", "M4 9 L20 9 M4 14 L20 14 M10 4 L10 20", "s"), ("p", "M13 11 L17 17 M17 11 L13 17", "a")],
    "ellipse": [("e", 12, 12, 9, 6, "s")],
    "delete_pages": [("p", PAGE, "s"), ("p", "M9 11 L15 17 M15 11 L9 17", "a")],
    "insert_blank": [("p", PAGE, "s"), ("p", "M12 11 L12 17 M9 14 L15 14", "a")],
    "insert_pdf": [("p", PAGE, "s"), ("p", "M2 14 L12 14 M9 11 L12 14 L9 17", "a")],
    "rotate_l": [("p", "M5 12 C5 16 8 19 12 19 C16 19 19 16 19 12 C19 8 16 5 12 5 L9 5", "s"), ("p", "M12 2 L9 5 L12 8", "a")],
    "rotate_r": [("p", "M19 12 C19 16 16 19 12 19 C8 19 5 16 5 12 C5 8 8 5 12 5 L15 5", "s"), ("p", "M12 2 L15 5 L12 8", "a")],
    "extract": [("p", "M5 3 L13 3 L17 7 L17 21 L5 21 Z", "s"), ("p", "M10 14 L22 14 M19 11 L22 14 L19 17", "a")],
    "split": [("e", 7, 17, 3, 3, "s"), ("e", 17, 17, 3, 3, "s"), ("p", "M9 15 L18 4 M15 15 L6 4", "a")],
    "merge": [("r", 3, 4, 10, 14, 1, "s"), ("r", 11, 7, 10, 14, 1, "a")],
    "move_up": [("p", "M12 19 L12 6 M6 11 L12 5 L18 11", "s")],
    "move_down": [("p", "M12 5 L12 18 M6 13 L12 19 L18 13", "s")],
    "signature": [("p", "M3 17 C6 9 8 19 11 12 C12 9 14 10 15 13 C16 16 18 14 21 11", "a"), ("p", "M3 21 L21 21", "s")],
    "stamp": [("p", "M9 3 L15 3 L15 9 L19 13 L19 15 L5 15 L5 13 L9 9 Z", "s"), ("p", "M4 19 L20 19 L20 21.5 L4 21.5 Z", "a")],
    "date": [("r", 4, 5, 16, 15, 2, "s"), ("p", "M4 10 L20 10 M8 3 L8 7 M16 3 L16 7", "a")],
    "calibrate": [("r", 3, 8, 18, 7, 1, "s"), ("p", "M7 8 L7 11.5 M11 8 L11 12.5 M15 8 L15 11.5", "a"),
                  ("p", "M6 20 L18 20 M6 18.5 L6 21.5 M18 18.5 L18 21.5", "s")],
    "measure": [("p", "M3 17 L17 3 L21 7 L7 21 Z", "s"), ("p", "M7 13 L9 15 M10 10 L12 12 M13 7 L15 9", "a")],
    "area": [("p", "M4 8 L12 4 L20 9 L18 19 L6 18 Z", "s"), ("p", "M8 11 L16 11 M8 14 L16 14", "a")],
    "clear": [("p", "M4 7 L20 7 M9 7 L9 4 L15 4 L15 7 M6 7 L7 20 L17 20 L18 7", "s")],
    "snap": [("p", "M6 4 L6 12 C6 18 18 18 18 12 L18 4", "s"), ("p", "M6 8 L10 8 M14 8 L18 8", "a")],
    "ortho": [("p", "M4 20 L4 4 M4 20 L20 20", "s"), ("p", "M4 20 L16 8", "a")],
    "layers": [("p", "M12 4 L21 9 L12 14 L3 9 Z", "s"), ("p", "M3 13 L12 18 L21 13", "a"), ("p", "M3 16.5 L12 21.5 L21 16.5", "s")],
    "thumbs": [("r", 4, 4, 7, 7, 1, "s"), ("r", 13, 4, 7, 7, 1, "s"), ("r", 4, 13, 7, 7, 1, "s"), ("r", 13, 13, 7, 7, 1, "a")],
    "history": [("p", "M4 12 C4 7.5 7.5 4 12 4 C16.5 4 20 7.5 20 12 C20 16.5 16.5 20 12 20 C9 20 6.8 18.6 5.5 16.5", "s"),
                ("p", "M12 8 L12 12 L15 14", "a"), ("p", "M3 7 L4 12 L9 11", "a")],
    "markups": [("p", "M8 6 L21 6 M8 12 L21 12 M8 18 L21 18", "s"), ("e", 4, 6, 1, 1, "fa"), ("e", 4, 12, 1, 1, "fa"), ("e", 4, 18, 1, 1, "fa")],
    "csv": [("r", 3, 5, 18, 14, 1, "s"), ("p", "M3 10 L21 10 M3 15 L21 15 M9 5 L9 19", "a")],
    "prev": [("p", "M15 5 L7 12 L15 19", "s")],
    "next": [("p", "M9 5 L17 12 L9 19", "s")],
    "first": [("p", "M16 5 L8 12 L16 19 M6 5 L6 19", "s")],
    "last": [("p", "M8 5 L16 12 L8 19 M18 5 L18 19", "s")],
    "refresh": [("p", "M19 12 C19 16 16 19 12 19 C8 19 5 16 5 12 C5 8 8 5 12 5 C14 5 16 6 17.5 8", "s"), ("p", "M18 3 L18 8 L13 8", "a")],
    "plus": [("p", "M12 5 L12 19 M5 12 L19 12", "a")],
    "trash": [("p", "M4 7 L20 7 M9 7 L9 4 L15 4 L15 7 M6 7 L7 20 L17 20 L18 7", "s")],
    "folder_add": [("p", "M3 6 L9 6 L11 8 L21 8 L21 19 L3 19 Z", "s"), ("p", "M12 11 L12 17 M9 14 L15 14", "a")],
}

_cache = {}


def make_icon(name, ink="#1B1717", accent="#880F12", size=24):
    key = (name, ink, accent, size)
    if key in _cache:
        return _cache[key]
    shapes = ICONS.get(name)
    if shapes is None:
        return QIcon()
    scale = 2
    pm = QPixmap(size * scale, size * scale)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(scale)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    k = size / 24.0
    p.scale(k, k)
    colors = {"s": QColor(ink), "a": QColor(accent), "f": QColor(ink), "fa": QColor(accent)}
    for shp in shapes:
        kind, style = shp[0], shp[-1]
        col = colors[style]
        pen = QPen(col, 1.7)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        fill = style in ("f", "fa")
        p.setPen(Qt.NoPen if fill else pen)
        p.setBrush(col if fill else Qt.NoBrush)
        if kind == "p":
            path = QPainterPath()
            t = re.findall(r"[MLCZ]|-?\d+\.?\d*", shp[1])
            i = 0
            while i < len(t):
                c = t[i]
                if c == "M":
                    path.moveTo(float(t[i + 1]), float(t[i + 2])); i += 3
                elif c == "L":
                    path.lineTo(float(t[i + 1]), float(t[i + 2])); i += 3
                elif c == "C":
                    path.cubicTo(*(float(x) for x in t[i + 1:i + 7])); i += 7
                elif c == "Z":
                    path.closeSubpath(); i += 1
                else:
                    i += 1
            p.drawPath(path)
        elif kind == "r":
            x, y, w, h, r = shp[1:6]
            if r:
                p.drawRoundedRect(QRectF(x, y, w, h), r, r)
            else:
                p.drawRect(QRectF(x, y, w, h))
        elif kind == "e":
            cx, cy, rx, ry = shp[1:5]
            p.drawEllipse(QRectF(cx - rx, cy - ry, 2 * rx, 2 * ry))
    p.end()
    icon = QIcon(pm)
    # greyed version for disabled state
    dis = QPixmap(pm)
    q = QPainter(dis)
    q.setCompositionMode(QPainter.CompositionMode_SourceIn)
    q.fillRect(dis.rect(), QColor(160, 150, 150, 120))
    q.end()
    icon.addPixmap(dis, QIcon.Disabled)
    _cache[key] = icon
    return icon
