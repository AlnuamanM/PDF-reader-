D&A PDF reader
=============
Read, mark up, edit, merge, delete pages, export to Word.

Run from source (any OS, for testing):
    pip install -r requirements.txt
    python main.py [file.pdf]

Build the Windows program + installer:
    Easiest (no Python needed): GitHub Actions. Upload all files of this folder to a repository
    (workflow: .github\workflows\build.yml), open the Actions tab, wait for the green tick and
    download "DAPDFReader-Setup" from the run's Artifacts.
    On your own PC: install Python 3.10+ (tick "Add to PATH") and Inno Setup, then double-click
    build.bat  ->  dist\DAPDFReader\DAPDFReader.exe  and  installer_output\DAPDFReader-Setup.exe

Brand: logo and icons live in the assets folder (made from the D&A logo, without the engineering
text). Colours are defined at the top of main.py (LIGHT / DARK).

Reading:   Ctrl+O open | PgUp/PgDn pages | Ctrl+wheel or Ctrl +/- zoom | Ctrl+0 fit width
           Ctrl+F search (Enter / F3 next, Shift+F3 previous) | R rotate view | N night mode
           F11 fullscreen (Esc exits) | drag to select text, Ctrl+C copy
Mark up:   select text, then Highlight / Underline / Strike (or right-click for "Highlight + note")
           Note: click the button, then click on the page | click a note or mark to edit/delete it
Add text:  click "Add text", click on the page, type (Arabic works)
Edit text: select the words, click "Edit text", type the replacement
Pages:     "Delete pages" (e.g. 2,5-7) | "Merge PDFs" | "To Word" | Save (Ctrl+S) | Save as
Undo/Redo: Ctrl+Z / Ctrl+Y (last 10 steps). Nothing changes in your file until you Save.
The last page, zoom and rotation are remembered per file; the last file reopens on start.
