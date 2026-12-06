"""Automatic updates from GitHub releases.
The program asks GitHub for the latest release of UPDATE_REPO; if it is newer than CREDITS['version'] it offers
to download the installer (DAPDFReader-Setup.exe) and runs it silently, then the new version starts by itself."""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QTextBrowser, QVBoxLayout)

from util import APP_NAME, CREDITS, UPDATE_REPO, is_store_install

ASSET = "DAPDFReader-Setup.exe"
HEADERS = {"User-Agent": "DA-PDF-Reader-updater", "Accept": "application/vnd.github+json"}


def parse_version(s):
    return tuple(int(x) for x in re.findall(r"\d+", s or "")[:4]) or (0,)


def current_version():
    return CREDITS["version"]


def fetch_latest(timeout=10):
    """Latest release info: {'version', 'notes', 'url', 'size', 'page'}; None if there is no installer in it."""
    url = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    asset = next((a for a in data.get("assets", []) if a.get("name", "").lower() == ASSET.lower()), None) \
        or next((a for a in data.get("assets", []) if a.get("name", "").lower().endswith(".exe")), None)
    if not asset:
        return None
    return {"version": data.get("tag_name", "").lstrip("vV"), "notes": data.get("body") or "",
            "url": asset["browser_download_url"], "size": int(asset.get("size") or 0),
            "page": data.get("html_url", "")}


def is_newer(info):
    return bool(info) and parse_version(info["version"]) > parse_version(current_version())


class CheckThread(QThread):
    result = Signal(object)        # dict or None
    failed = Signal(str)

    def run(self):
        try:
            self.result.emit(fetch_latest())
        except Exception as ex:  # noqa: BLE001
            self.failed.emit(str(ex))


class DownloadThread(QThread):
    progress = Signal(int, int)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, info):
        super().__init__()
        self.info = info
        self.stop = False

    def run(self):
        path = os.path.join(tempfile.gettempdir(), f"DAPDFReader-Setup-{self.info['version']}.exe")
        try:
            req = urllib.request.Request(self.info["url"], headers={"User-Agent": HEADERS["User-Agent"]})
            with urllib.request.urlopen(req, timeout=30) as r, open(path + ".part", "wb") as f:
                total = int(r.headers.get("Content-Length") or self.info.get("size") or 0)
                got = 0
                while True:
                    if self.stop:
                        raise RuntimeError("Cancelled")
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    self.progress.emit(got, total)
            if total and got != total:
                raise RuntimeError("The download was incomplete. Please try again.")
            os.replace(path + ".part", path)
            self.done.emit(path)
        except Exception as ex:  # noqa: BLE001
            try:
                os.remove(path + ".part")
            except OSError:
                pass
            self.failed.emit(str(ex))


def run_installer(path):
    """Start the installer silently. The installer closes this program, installs and starts the new version."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return False
    subprocess.Popen([path, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
                     close_fds=True, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    return True


class UpdateDialog(QDialog):
    """Shows the new version and downloads it. Result: accepted -> self.path holds the downloaded installer."""
    SKIP = 2

    def __init__(self, parent, info, store):
        super().__init__(parent)
        self.info, self.store, self.path, self.thread = info, store, None, None
        self.setWindowTitle("Update available")
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        t = QLabel(f"<h3 style='margin:0'>{APP_NAME} {info['version']} is available</h3>"
                   f"<div>You have version {current_version()}.</div>")
        lay.addWidget(t)
        notes = QTextBrowser()
        notes.setPlainText(info["notes"] or "Improvements and fixes.")
        notes.setMaximumHeight(220)
        lay.addWidget(QLabel("What's new:"))
        lay.addWidget(notes)
        self.bar = QProgressBar()
        self.bar.hide()
        lay.addWidget(self.bar)
        self.status = QLabel("")
        lay.addWidget(self.status)
        self.auto = QCheckBox("Check for updates automatically when the program starts")
        self.auto.setChecked(bool(store.get("auto_update", True)))
        self.auto.toggled.connect(lambda on: store.set("auto_update", on))
        lay.addWidget(self.auto)
        row = QHBoxLayout()
        self.b_skip = QPushButton("Skip this version")
        self.b_skip.clicked.connect(lambda: self.done(self.SKIP))
        self.b_later = QPushButton("Later")
        self.b_later.clicked.connect(self.reject)
        self.b_go = QPushButton("Update now")
        self.b_go.setObjectName("primary")
        self.b_go.setDefault(True)
        self.b_go.clicked.connect(self.download)
        row.addWidget(self.b_skip)
        row.addStretch()
        row.addWidget(self.b_later)
        row.addWidget(self.b_go)
        lay.addLayout(row)

    def download(self):
        self.b_go.setEnabled(False)
        self.b_skip.setEnabled(False)
        self.bar.show()
        self.bar.setRange(0, 0)
        self.status.setText("Downloading…")
        self.thread = DownloadThread(self.info)
        self.thread.progress.connect(self._progress)
        self.thread.done.connect(self._done)
        self.thread.failed.connect(self._failed)
        self.thread.start()

    def _progress(self, got, total):
        if total:
            self.bar.setRange(0, total)
            self.bar.setValue(got)
        self.status.setText(f"Downloading… {got / 1048576:.1f} MB" + (f" of {total / 1048576:.1f} MB" if total else ""))

    def _done(self, path):
        self.path = path
        self.status.setText("Downloaded. The program will close, update and open again.")
        self.accept()

    def _failed(self, msg):
        self.bar.hide()
        self.b_go.setEnabled(True)
        self.b_skip.setEnabled(True)
        self.status.setText("Download failed: " + msg)

    def reject(self):
        if self.thread and self.thread.isRunning():
            self.thread.stop = True
            self.thread.wait(3000)
        super().reject()


class UpdateBar(QFrame):
    """A coloured bar under the ribbon: 'Version x is available  [Update now] [What's new] [Later]'."""

    def __init__(self, updater):
        super().__init__()
        self.up = updater
        self.info = None
        self.setObjectName("updateBar")
        self.setStyleSheet("QFrame#updateBar { background: #FFF4CE; border-bottom: 1px solid #E5C76B; }"
                           "QLabel { color: #5A4500; }")
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 5, 12, 5)
        self.icon = QLabel("⬆")
        self.icon.setStyleSheet("font-size:16px; font-weight:700; color:#B07800;")
        self.text = QLabel("")
        go = QPushButton("Update now")
        go.setObjectName("primary")
        go.clicked.connect(self._go)
        news = QPushButton("What's new")
        news.clicked.connect(self._go)
        later = QPushButton("Later")
        later.clicked.connect(self.hide)
        skip = QPushButton("Skip this version")
        skip.clicked.connect(self._skip)
        h.addWidget(self.icon)
        h.addWidget(self.text, 1)
        for b in (go, news, later, skip):
            h.addWidget(b)
        self.hide()

    def show_info(self, info):
        from i18n import tr
        self.info = info
        self.text.setText(tr("A new version is available:") + f"  <b>{APP_NAME} {info['version']}</b>   "
                          f"({tr('you have')} {current_version()})")
        self.show()

    def _go(self):
        if self.info:
            self.up.open_dialog(self.info)

    def _skip(self):
        if self.info:
            self.up.store.set("update_skip", self.info["version"])
        self.hide()
        self.up.hide_badge()


class Updater:
    """Glue used by the main window: checks at start and every 2 hours; a found update is announced with a bar
    under the ribbon, a button in the status bar and a Windows notification – without interrupting the work."""
    INTERVAL_H = 2

    def __init__(self, window, store):
        from PySide6.QtCore import QTimer
        self.win, self.store = window, store
        self.thread = None
        self.found = None
        self.tray = None
        self.bar = UpdateBar(self)
        self.badge = QPushButton("⬆ Update available")
        self.badge.setFlat(True)
        self.badge.setStyleSheet("QPushButton { color: #B07800; font-weight: 600; border: none; padding: 0 8px; }")
        self.badge.clicked.connect(lambda: self.found and self.open_dialog(self.found))
        self.badge.hide()
        self.timer = QTimer(window)
        self.timer.timeout.connect(lambda: self.check(silent=True, force=True))
        self.timer.start(self.INTERVAL_H * 3600 * 1000)

    def check(self, silent=False, force=False):
        if is_store_install():
            # Microsoft Store copy: the Store installs updates by itself (Store policy forbids self-updating)
            if not silent:
                QMessageBox.information(self.win, APP_NAME,
                                        "This copy comes from the Microsoft Store.\n"
                                        "Updates are installed automatically by the Store.")
            return
        if self.thread and self.thread.isRunning():
            return
        if silent:
            if not self.store.get("auto_update", True):
                return
            if not force and time.time() - float(self.store.get("update_checked", 0)) < 3600:
                if self.found:
                    self.announce(self.found)
                return
        self.thread = CheckThread()
        self.thread.result.connect(lambda info: self._result(info, silent))
        self.thread.failed.connect(lambda msg: self._failed(msg, silent))
        self.thread.start()
        if not silent:
            self.win.statusBar().showMessage("Checking for updates…", 4000)

    def _failed(self, msg, silent):
        if not silent:
            QMessageBox.information(self.win, APP_NAME, "Could not check for updates.\n"
                                    "Check the internet connection and try again.\n\n" + msg)

    def _result(self, info, silent):
        self.store.set("update_checked", time.time())
        if not is_newer(info):
            self.found = None
            self.hide_badge()
            if not silent:
                QMessageBox.information(self.win, APP_NAME, f"You have the latest version ({current_version()}).")
            return
        self.found = info
        if silent:
            if self.store.get("update_skip") == info["version"]:
                return
            self.announce(info)
        else:
            self.open_dialog(info)

    def announce(self, info):
        """Tell about the update without stopping the user."""
        self.bar.show_info(info)
        self.badge.setText(f"⬆ Update {info['version']}")
        self.badge.show()
        if self.store.get("update_notified") != info["version"]:
            self.store.set("update_notified", info["version"])
            self._notify(info)

    def _notify(self, info):
        try:
            from PySide6.QtWidgets import QSystemTrayIcon
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            if self.tray is None:
                self.tray = QSystemTrayIcon(self.win.windowIcon(), self.win)
                self.tray.messageClicked.connect(lambda: self.found and self.open_dialog(self.found))
            self.tray.show()
            self.tray.showMessage(APP_NAME, f"Version {info['version']} is available. Click to update.",
                                  QSystemTrayIcon.Information, 10000)
        except Exception:
            pass

    def hide_badge(self):
        self.badge.hide()
        self.bar.hide()
        if self.tray:
            self.tray.hide()

    def open_dialog(self, info):
        d = UpdateDialog(self.win, info, self.store)
        r = d.exec()
        if r == UpdateDialog.SKIP:
            self.store.set("update_skip", info["version"])
            self.hide_badge()
        elif r == QDialog.Accepted and d.path:
            self.install(d.path)

    def install(self, path):
        if not (os.name == "nt" and getattr(sys, "frozen", False)):
            QMessageBox.information(self.win, APP_NAME, f"The installer was downloaded to:\n{path}\n\nRun it to update.")
            return
        # close the window first (it asks to save unsaved changes); then the installer takes over
        if self.win.close():
            run_installer(path)
