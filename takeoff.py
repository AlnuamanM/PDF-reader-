"""Measurements, counts and comments of a PDF as an Excel workbook (quantity take-off + review list)."""
import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import engineering as eng

HEAD = PatternFill("solid", fgColor="880F12")


def _sheet(wb, title, header, rows, widths, rtl=False):
    ws = wb.create_sheet(title)
    ws.sheet_view.rightToLeft = rtl
    ws.append(header)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = HEAD
        c.alignment = Alignment(horizontal="center", vertical="center")
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    return ws


def _date(s):
    """PDF date 'D:20261210...' -> 2026-12-10 10:30"""
    s = (s or "").replace("D:", "")
    try:
        return datetime.datetime.strptime(s[:12], "%Y%m%d%H%M").strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ""


def export_xlsx(markups, unit, path, source=""):
    """markups: Viewer.list_markups(). unit: display unit for lengths (areas are unit²)."""
    lu, au = eng.UNITS[unit], eng.UNITS[unit] ** 2
    meas = [m for m in markups if m["meas"]]
    counts = [m for m in markups if m.get("count")]
    other = [m for m in markups if not m["meas"] and not m.get("count")]

    wb = Workbook()
    wb.remove(wb.active)
    tl = sum(m["meas"]["value"] for m in meas if m["meas"]["kind"] == "len") / lu
    ta = sum(m["meas"]["value"] for m in meas if m["meas"]["kind"] == "area") / au
    groups = {}
    for m in counts:
        g = groups.setdefault(m["count"], [0, set()])
        g[0] += 1
        g[1].add(m["page"] + 1)
    rows = [["File", source], ["Exported", datetime.datetime.now().strftime("%Y-%m-%d %H:%M")], [],
            ["Total length", round(tl, 3), unit], ["Total area", round(ta, 3), unit + "²"], [],
            ["Count", "Quantity", "Pages"]]
    rows += [[k, v[0], ", ".join(map(str, sorted(v[1])))] for k, v in sorted(groups.items())]
    ws = _sheet(wb, "Summary", ["Item", "Value", "Unit"], rows, [26, 16, 30])
    for r in (5, 6):
        ws.cell(r, 1).font = Font(bold=True)
    ws.cell(8, 1).font = ws.cell(8, 2).font = ws.cell(8, 3).font = Font(bold=True)

    _sheet(wb, "Measurements", ["Page", "Type", "Value", "Unit", "Note"],
           [[m["page"] + 1, "Length" if m["meas"]["kind"] == "len" else "Area",
             round(m["meas"]["value"] / (lu if m["meas"]["kind"] == "len" else au), 3),
             unit if m["meas"]["kind"] == "len" else unit + "²", m["content"]]
            for m in sorted(meas, key=lambda m: m["page"])], [8, 12, 14, 8, 50])
    _sheet(wb, "Counts", ["Page", "Group", "Label"],
           [[m["page"] + 1, m["count"], m["content"]] for m in sorted(counts, key=lambda m: (m["count"], m["page"]))],
           [8, 22, 30])
    _sheet(wb, "Comments", ["Page", "Type", "Comment", "Date"],
           [[m["page"] + 1, m["type"], m["content"], _date(m.get("date"))]
            for m in sorted(other, key=lambda m: m["page"])], [8, 16, 70, 18])
    wb.save(path)
    return {"measurements": len(meas), "counts": len(counts), "comments": len(other)}
