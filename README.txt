D&A PDF reader
==============
Tabs (ribbon): File | Home | Edit | Annotate | Pages | Sign & Stamp | Measure | View
Home page: recent files with previews + search for PDF files (by name or inside the text).
Side panels: Pages, Bookmarks, Layers (left) and Find, Changes (history), Markups (right).

Build (Windows): upload all files to GitHub (keep .github/workflows/build.yml) -> Actions -> download
the artifact DAPDFReader-Setup. Or run build.bat locally.
Run from source: pip install -r requirements.txt ; python main.py

Files: main.py (window) viewer.py (document view) ribbon.py panels.py home.py dialogs.py
       engineering.py (scale/measure/snap) icons.py brand.py util.py
License note: PyMuPDF is AGPL; selling closed-source needs an Artifex commercial license.
