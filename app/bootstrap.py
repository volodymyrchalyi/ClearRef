"""Start the bundled desktop runtime and report failures in a readable log."""

import faulthandler
import os
from pathlib import Path
import platform
import sys
import tempfile
import traceback


# Keep the directory cookies open for the lifetime of the process.
dll_directories = []


def configure_runtime():
    here = Path(__file__).resolve().parent
    runtime = here.parent / "runtime"
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    if os.name != "nt":
        return
    qt = runtime / "PySide6"
    for folder in (runtime, qt, runtime / "shiboken6"):
        if not folder.is_dir():
            raise FileNotFoundError(f"Missing folder: {folder}. Extract the complete ZIP into one folder.")
        dll_directories.append(os.add_dll_directory(str(folder)))
    plugins = qt / "plugins"
    windows_plugin = plugins / "platforms" / "qwindows.dll"
    if not windows_plugin.is_file():
        raise FileNotFoundError(f"Missing file: {windows_plugin}. Extract the complete ZIP into one folder.")
    os.environ["PATH"] = os.pathsep.join((str(qt), str(runtime), os.environ.get("PATH", "")))
    os.environ["QT_PLUGIN_PATH"] = str(plugins)
    os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(windows_plugin.parent)


def startup_check():
    from PySide6.QtCore import qVersion
    from PySide6.QtGui import QImageReader
    from PySide6.QtWidgets import QApplication
    from board import BoardWindow
    import sqlite3

    app = QApplication([sys.argv[0]])
    view = BoardWindow()
    view.show()
    app.processEvents()
    print(f"Qt {qVersion()}, platform {app.platformName()}, SQLite {sqlite3.sqlite_version}", flush=True)
    formats = {bytes(fmt).decode("ascii") for fmt in QImageReader.supportedImageFormats()}
    for expected in ("png", "jpeg", "webp"):
        if expected not in formats:
            raise RuntimeError(f"Missing image codec: {expected}")
    print("STARTUP OK", flush=True)
    view.close()


def run():
    if sys.stderr is not None:
        faulthandler.enable()
    print(f"ClearRef | {platform.system()} {platform.machine()} | Python {platform.python_version()}",
          flush=True)
    configure_runtime()
    print("Runtime directories initialized.", flush=True)
    if sys.argv[1:] == ["--check-startup"]:
        startup_check()
        return 0

    from board import main
    print("Board modules loaded.", flush=True)
    return main()


if __name__ == "__main__":
    log = None
    if sys.stdout is None or sys.stderr is None:
        try:
            log_path = Path(tempfile.gettempdir()) / "ClearRef-startup.log"
            log = log_path.open("w", encoding="utf-8", buffering=1)
            sys.stdout = sys.stderr = log
        except OSError:
            pass
    try:
        sys.exit(run())
    except Exception:
        if sys.stderr is not None:
            traceback.print_exc()
        if log is not None and os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f"ClearRef could not start. See:\n{log_path}",
                                           "ClearRef", 0x10)
        sys.exit(1)
