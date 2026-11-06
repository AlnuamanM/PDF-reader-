@echo off
REM Build D&A PDF reader (run on Windows with Python 3.10+ installed)
py -m pip install -r requirements.txt pyinstaller
py build.py
pause
