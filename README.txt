D&A PDF reader
==============
Tabs (ribbon): File | Print | Home | Edit | Annotate | Pages | Sign & Stamp | Measure | View
Print center (Ctrl+P): live preview, printer/copies/duplex, paper A4..A0, to drawing scale, poster tiles,
  N pages per sheet, print area / what's on screen, plot stamp, watermark, Save as PDF (vector).
Measure tab: calibrate/scale, length, area, count (doors, windows...), compare two revisions (overlay).
Home page: recent files with previews + search for PDF files (by name or inside the text).
Side panels: Pages, Bookmarks, Layers (left) and Find, Changes (history), Markups (right).

Build (Windows): upload all files to GitHub (keep .github/workflows/build.yml) -> Actions -> download
the artifact DAPDFReader-Setup. Or run build.bat locally.
Run from source: pip install -r requirements.txt ; python main.py

Files: main.py (window) viewer.py (document view) ribbon.py panels.py home.py dialogs.py printing.py compare.py
       inline.py (direct text editing) fontfiles.py translate.py
       engineering.py (scale/measure/snap) icons.py brand.py util.py
License: free software under the GNU AGPL v3 (see LICENSE), because it is built on PyMuPDF (AGPL).
Microsoft Store: every build on GitHub Actions also makes msix_output/DAPDFReader_<version>.msix (artifact
  DAPDFReader-MSIX). Upload it in Partner Center. Raise "version" in util.py for each Store update.
  Locally (needs the Windows SDK): py build.py, then py msix\build_msix.py
  The Store copy does not update itself; the Store delivers its updates.
