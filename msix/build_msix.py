"""Packs the PyInstaller build (dist/DAPDFReader) into an MSIX for the Microsoft Store.

Run after build.py:   python msix/build_msix.py
Output:               msix_output/DAPDFReader_<version>.msix  (upload it in Partner Center > Packages)

The Store signs the package itself, so nothing is signed here. Needs the Windows SDK (makeappx.exe),
which GitHub's windows-latest runners already have.
"""
import glob
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NAME = "DAPDFReader"


def store_version():
    """util.py "3.14" -> "3.14.0.0" (the Store needs four numbers and the last one must be 0)."""
    raw = re.search(r'"version":\s*"([^"]+)"', (ROOT / "util.py").read_text(encoding="utf-8")).group(1)
    parts = [int(x) for x in re.findall(r"\d+", raw)][:3]
    parts += [0] * (3 - len(parts))
    if any(p > 65535 for p in parts):
        sys.exit(f"Version {raw} has a number above 65535, which MSIX does not allow")
    return ".".join(map(str, parts)) + ".0"


def find_makeappx():
    roots = []
    try:
        import winreg
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows Kits\Installed Roots",
                                    0, winreg.KEY_READ | view) as k:
                    roots.append(winreg.QueryValueEx(k, "KitsRoot10")[0])
            except OSError:
                pass
    except ImportError:
        pass
    roots += [os.path.expandvars(r"%ProgramFiles(x86)%\Windows Kits\10"), r"D:\Windows Kits\10",
              r"D:\Program Files (x86)\Windows Kits\10"]
    for root in dict.fromkeys(roots):
        hits = sorted(glob.glob(os.path.join(root, "bin", "*", "x64", "makeappx.exe")), reverse=True)
        if hits:
            return hits[0]
    return shutil.which("makeappx")


def main():
    exe_dir = ROOT / "dist" / NAME
    if not (exe_dir / f"{NAME}.exe").is_file():
        sys.exit(f"{exe_dir / (NAME + '.exe')} not found - run build.py first")

    version = store_version()
    print("MSIX version", version)

    pkg = ROOT / "build" / "msix_package"
    if pkg.exists():
        shutil.rmtree(pkg)
    shutil.copytree(exe_dir, pkg)

    # MSIX reserves the names [Content_Types].xml and _rels/.rels. python-docx ships an unused unzipped
    # template with both (at run time it uses templates/default.docx), so leave that folder out.
    for d in [p for p in pkg.rglob("default-docx-template") if p.is_dir()]:
        print("Leaving out", d.relative_to(pkg))
        shutil.rmtree(d)
    for f in [p for p in pkg.rglob("*") if p.is_file() and (p.name == "[Content_Types].xml" or p.parent.name == "_rels")]:
        print("Leaving out", f.relative_to(pkg))
        f.unlink()
    # makeappx rejects some file names, e.g. with '+' ("GMT+1" time-zone files of Tcl, PyMuPDF's optional
    # layout model). The program uses neither, so they are left out too.
    for f in [p for p in pkg.rglob("*") if p.is_file() and "+" in p.name]:
        print("Leaving out", f.relative_to(pkg))
        f.unlink()

    subprocess.check_call([sys.executable, str(HERE / "make_assets.py"), str(ROOT / "assets" / "app.png"),
                           str(pkg / "Assets")])

    manifest = (HERE / "AppxManifest.xml").read_text(encoding="utf-8").replace("__VERSION__", version)
    (pkg / "AppxManifest.xml").write_text(manifest, encoding="utf-8")

    makeappx = find_makeappx()
    if not makeappx:
        sys.exit("makeappx.exe not found - install the Windows SDK")
    print("Using", makeappx)

    out_dir = ROOT / "msix_output"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / f"{NAME}_{version}.msix"
    if out.exists():
        out.unlink()
    subprocess.check_call([makeappx, "pack", "/d", str(pkg), "/p", str(out), "/o"])
    print(f"\nStore package: {out}")


if __name__ == "__main__":
    main()
