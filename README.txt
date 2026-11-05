Simple PDF Reader
=================
Run from source (any OS, for testing):
    pip install -r requirements.txt
    python main.py [file.pdf]

Build the Windows program + installer:
    1) Install Python 3.10+ from python.org (tick "Add to PATH")
    2) Double-click build.bat      -> dist\SimplePDFReader\SimplePDFReader.exe
    3) Install Inno Setup, open installer.iss, press Compile
       -> installer_output\SimplePDFReader-Setup.exe

Shortcuts: Ctrl+O open | PgUp/PgDn pages | Ctrl+wheel or Ctrl +/- zoom | Ctrl+0 fit width
           Ctrl+F search (Enter / F3 next, Shift+F3 previous) | R rotate | N night mode
           F11 fullscreen (Esc exits) | drag-select text, Ctrl+C copy
The last page, zoom and rotation are remembered per file; the last file reopens on start.

No Windows PC with Python? Build online with GitHub Actions:
    1) Create a free GitHub account and a new (private) repository
    2) Upload all files of this folder (including the .github folder)
    3) Open the Actions tab -> "Build Windows installer" -> wait ~5 min
    4) Download SimplePDFReader-Setup from the run's Artifacts -> unzip -> run the Setup.exe
