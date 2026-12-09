"""Pick up new ClearRef versions dropped into the app folder and restart into them.

A new build is copied over the app files, with app/VERSION written last. The running
window notices the new VERSION, restarts by itself when the board has no unsaved
changes, and otherwise offers a restart button so nothing is lost.
"""

from pathlib import Path
import os
import sys

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from i18n import tr


APP_DIR = Path(__file__).resolve().parent
VERSION_FILE = APP_DIR / "VERSION"


def read_version():
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip() or "0"
    except OSError:
        return "0"


VERSION = read_version()


class UpdateWatcher(QObject):
    """Polls app/VERSION; emits available(version) once the file settles on a new value."""

    available = Signal(str)

    def __init__(self, parent=None, interval=1500):
        super().__init__(parent)
        self.seen = VERSION
        self.candidate = None
        self.timer = QTimer(self)
        self.timer.setInterval(interval)
        self.timer.timeout.connect(self.poll)
        self.timer.start()

    def poll(self):
        version = read_version()
        if version == self.seen:
            self.candidate = None
            return
        # Require the same new value on two polls in a row, so a half-copied build is never loaded.
        if version != self.candidate:
            self.candidate = version
            return
        self.seen = version
        self.candidate = None
        self.available.emit(version)


def restart_arguments(filename=""):
    script = APP_DIR / "bootstrap.py"
    arguments = [str(script)]
    if filename:
        arguments.append(filename)
    return arguments


def start_new_instance(filename=""):
    """Launch a fresh ClearRef process with the same interpreter (pythonw on Windows)."""
    executable = sys.executable
    if os.name == "nt" and executable.lower().endswith("python.exe"):
        windowless = executable[:-len("python.exe")] + "pythonw.exe"
        if os.path.exists(windowless):
            executable = windowless
    env_marker = "CLEARREF_UPDATED"
    os.environ[env_marker] = VERSION
    return QProcess.startDetached(executable, restart_arguments(filename), str(APP_DIR.parent))


def updated_message():
    previous = os.environ.pop("CLEARREF_UPDATED", "")
    if previous and previous != VERSION:
        return tr("ClearRef оновлено до версії {version}.", version=VERSION)
    if previous:
        return tr("ClearRef перезапущено (версія {version}).", version=VERSION)
    return ""
