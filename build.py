"""Builds D&A PDF reader: the program (PyInstaller) and, when Inno Setup is installed,
the Setup.exe installer.  Used by build.bat and by the GitHub Actions workflow."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
NAME = "DAPDFReader"
VERSION = re.search(r'"version":\s*"([^"]+)"', (ROOT / "util.py").read_text(encoding="utf-8")).group(1)
print("Version", VERSION)

subprocess.check_call([
    sys.executable, "-m", "PyInstaller", "--noconsole", "--onedir", "--noconfirm", "--clean",
    "--name", NAME, "--icon", "assets/app.ico",
    "--add-data", f"assets{os.pathsep}assets",
    "--collect-data", "ezdxf",      # ezdxf ships data files it reads at run time
    "--exclude-module", "tkinter",  # not used; pulled in by a dependency, adds ~900 files
    "main.py",
])
print(f"\nProgram folder: dist{os.sep}{NAME}  (run {NAME}.exe)")

iscc = shutil.which("iscc") or next(
    (p for p in (r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe", r"C:\Program Files\Inno Setup 6\ISCC.exe")
     if os.path.isfile(p)), None)
if iscc:
    subprocess.check_call([iscc, f"/DMyVersion={VERSION}", "installer.iss"])
    (ROOT / "installer_output" / "version.txt").write_text(VERSION, encoding="utf-8")
    print(f"Installer: installer_output{os.sep}{NAME}-Setup.exe")
else:
    print("Inno Setup not found - skipping the installer. Install it from jrsoftware.org to get Setup.exe.")
