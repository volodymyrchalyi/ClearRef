"""Register the .lopaboard file type for the current Windows user (icon + double-click opens ClearRef).

Only HKEY_CURRENT_USER is written, so no administrator rights are needed. The call is cheap and
idempotent: the registry is touched only when something differs.
"""

import os
import sys
from pathlib import Path

EXTENSION = ".lopaboard"
PROG_ID = "ClearRef.Board"
APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent


def desired():
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    if pythonw.exists():
        python = pythonw
    command = f'"{python}" "{APP_DIR / "bootstrap.py"}" "%1"'
    return {
        rf"Software\Classes\{EXTENSION}": {"": PROG_ID},
        rf"Software\Classes\{PROG_ID}": {"": "Дошка ClearRef", "FriendlyTypeName": "Дошка ClearRef"},
        rf"Software\Classes\{PROG_ID}\DefaultIcon": {"": f'"{ROOT / "ClearRef_file.ico"}",0'},
        rf"Software\Classes\{PROG_ID}\shell\open": {"": "Відкрити в ClearRef"},
        rf"Software\Classes\{PROG_ID}\shell\open\command": {"": command},
    }


def register():
    if os.name != "nt" or not (ROOT / "ClearRef_file.ico").exists():
        return False
    import winreg
    changed = False
    for key_path, values in desired().items():
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            for name, value in values.items():
                try:
                    current = winreg.QueryValueEx(key, name)[0]
                except OSError:
                    current = None
                if current != value:
                    winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
                    changed = True
    if changed:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED
    return changed
