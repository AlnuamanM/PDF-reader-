"""Checks for the code that writes into the user's PDF. Run: python -m unittest discover tests"""
import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pymupdf  # noqa: E402
import vectors  # noqa: E402


def shared_form_doc(pages=2, layer=False):
    """Pages that all draw the same form (like a title block): a red line, a text, then a blue line + text."""
    d = pymupdf.open()
    ocg = d.add_ocg("A-TB") if layer else 0
    fx = d.get_new_xref()
    props = f"/Properties<</oc1 {ocg} 0 R>>" if layer else ""
    d.update_object(fx, f"<</Type/XObject/Subtype/Form/BBox[0 0 595 842]/Resources<<{props}"
                        "/Font<</F1 <</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>>>")
    body = b"1 0 0 RG 3 w 50 700 m 300 700 l S BT /F1 20 Tf 50 650 Td (TITLE) Tj ET"
    if layer:
        body = b"/OC /oc1 BDC " + body + b" EMC"
    d.update_stream(fx, body + b" 0 0 1 RG 50 600 m 300 600 l S BT /F1 12 Tf 50 560 Td (keep) Tj ET")
    for _ in range(pages):
        pg = d.new_page()
        c = d.get_new_xref()
        d.update_object(c, "<<>>")
        d.update_stream(c, b"q /TB Do Q")
        d.xref_set_key(pg.xref, "Resources", f"<</XObject<</TB {fx} 0 R>>>>")
        d.xref_set_key(pg.xref, "Contents", f"{c} 0 R")
    return d, ocg


class Edits(unittest.TestCase):
    def test_delete_in_shared_form_stays_on_its_page(self):
        d, _ = shared_form_doc()
        o = vectors.PageObjects(d, d[0])
        vectors.delete_objects(d, o, [("path", 0)])
        self.assertEqual([len(pg.get_drawings()) for pg in d], [1, 2])
        self.assertIn("TITLE", d[1].get_text())

    def test_move_in_shared_form_stays_on_its_page(self):
        d, _ = shared_form_doc()
        o = vectors.PageObjects(d, d[0])
        vectors.transform_many(d, o, [("path", 0, pymupdf.Matrix(1, 0, 0, 1, 0, 30))])
        y = [min(dr["rect"].y0 for dr in pg.get_drawings()) for pg in d]
        self.assertAlmostEqual(y[1] - y[0], -30, delta=1)

    def test_delete_layer_on_shared_form_keeps_page_valid(self):
        d, ocg = shared_form_doc(layer=True)
        vectors.delete_layer(d, [vectors.PageObjects(d, pg) for pg in d], ocg)
        for pg in d:
            self.assertEqual(pg.get_text().split(), ["keep"])
            self.assertEqual(len(pg.get_drawings()), 1)
        for x in range(1, d.xref_length()):
            if d.xref_get_key(x, "Subtype")[1] == "/Form":
                st = d.xref_stream(x)
                self.assertEqual(st.count(b"BT"), st.count(b"ET"))     # no half-cut text blocks
                self.assertIn(b"0 0 1 RG", st)

    def test_numbers_never_in_exponent_form(self):
        self.assertEqual(vectors._num(3.09e-05), "0.000031")
        self.assertEqual(vectors._num(-1e-9), "0")


    def test_close_after_rectangle_draws_no_extra_line(self):
        d = pymupdf.open()
        pg = d.new_page()
        sh = pg.new_shape()
        sh.draw_circle((100, 100), 20)
        sh.draw_rect(pymupdf.Rect(300, 300, 400, 350))
        sh.finish(closePath=True)          # writes "h" after the rectangle
        sh.commit()
        o = vectors.PageObjects(d, pg)
        longest = max(abs(a - b) for p in o.paths for a, b in p["segs"])
        self.assertLess(longest, 110)


class Exports(unittest.TestCase):
    def test_dxf_keeps_layers_and_real_size(self):
        import ezdxf
        import cad_export
        from ezdxf import bbox
        d = pymupdf.open()
        pg = d.new_page()
        ocg = d.add_ocg("A-WALL")
        sh = pg.new_shape()
        sh.draw_rect(pymupdf.Rect(100, 100, 100 + 72 / 25.4 * 90, 200))    # 90 mm on paper
        sh.finish(color=(0, 0, 0), width=1, oc=ocg)
        sh.commit()
        pg.insert_text((100, 300), "ROOM", fontsize=12)
        f = os.path.join(tempfile.mkdtemp(), "t.dxf")
        n = cad_export.export_dxf(d, [0], f, lambda p: 25.4 / 72 * 50)     # 1:50
        self.assertEqual(n["texts"], 1)
        x = ezdxf.readfile(f)
        walls = x.modelspace().query('*[layer=="A-WALL"]')
        self.assertEqual(len(walls), 1)
        self.assertAlmostEqual(bbox.extents(walls).size.x, 4500, delta=1)    # 90 mm x 50 = 4.5 m

    def test_excel_has_totals(self):
        import takeoff
        from openpyxl import load_workbook
        mk = [{"page": 0, "type": "Measure len", "count": None, "content": "", "meas": {"kind": "len", "value": 2500.0},
               "rect": None},
              {"page": 1, "type": "Count: Door", "count": "Door", "content": "Door #1", "meas": None, "rect": None},
              {"page": 1, "type": "Square", "count": None, "content": "check slab", "meas": None, "rect": None,
               "date": "D:20261210103000"}]
        f = os.path.join(tempfile.mkdtemp(), "t.xlsx")
        takeoff.export_xlsx(mk, "m", f, "a.pdf")
        wb = load_workbook(f)
        s = wb["Summary"]
        self.assertEqual(s["B5"].value, 2.5)
        self.assertEqual(s["A9"].value, "Door")
        self.assertEqual(wb["Comments"]["C2"].value, "check slab")


class Viewer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
        import main
        from util import Store
        cls.w = main.MainWindow(Store())

    def open(self, doc, **save):
        f = os.path.join(tempfile.mkdtemp(), "t.pdf")
        doc.save(f, **save)
        self.w.open_path(f)
        return self.w.cur(), f

    def test_password_kept_after_edit_and_undo(self):
        d = pymupdf.open()
        d.new_page().insert_text((72, 72), "secret")
        f = os.path.join(tempfile.mkdtemp(), "p.pdf")
        d.save(f, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
        from viewer import Viewer as V
        v = V(self.w)
        self.assertTrue(v.load(f, password="u"))
        from PySide6.QtCore import QPointF
        v.add_note(0, QPointF(100, 100), "x")
        v.undo_step()
        v.save()
        r = pymupdf.open(f)
        self.assertTrue(r.needs_pass)
        self.assertTrue(r.authenticate("u"))

    def test_delete_one_text_is_fast_on_a_busy_drawing(self):
        d = pymupdf.open()
        pg = d.new_page(width=2384, height=1684)
        for i in range(3000):
            pg.insert_text((20 + (i % 60) * 39, 20 + (i // 60) * 33), f"D{i}", fontsize=5)
        v, _ = self.open(d)
        v.set_tool("objects")
        n = len(v.text_blocks(0))
        v.osel = {"page": 0, "items": [("text", 0)]}
        t = time.time()
        v.delete_selected_objects()
        self.assertLess(time.time() - t, 5)
        self.assertEqual(len(v.text_blocks(0)), n - 1)


if __name__ == "__main__":
    unittest.main()
