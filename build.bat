@echo off
REM Build SimplePDFReader.exe (run on Windows with Python 3.10+ installed)
py -m pip install -r requirements.txt pyinstaller
py -m PyInstaller --noconsole --onedir --noconfirm --name SimplePDFReader main.py
echo.
echo Done. Program folder: dist\SimplePDFReader
echo To make a Setup.exe installer: open installer.iss with Inno Setup and press Compile.
pause
