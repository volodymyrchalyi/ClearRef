"""Родинне дерево (пілот): локальний сервер.

Запуск: Run_FamilyTree.cmd (через Python із ClearRef/runtime).
Дані: family.json і фото в папці DATA_DIR (за замовчуванням D:\\For Family Tree),
шлях можна змінити у config.json поруч із цим файлом.
"""
import json
import mimetypes
import os
import shutil
import socket
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")
PORT = 8765
VERSION = open(os.path.join(HERE, "VERSION"), encoding="utf-8").read().strip() \
    if os.path.exists(os.path.join(HERE, "VERSION")) else "dev"


def load_config():
    cfg = {"data_dir": r"D:\For Family Tree"}
    path = os.path.join(HERE, "config.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                cfg.update(json.load(f))
        except (OSError, ValueError):
            pass
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if args:
        cfg["data_dir"] = args[0]
    return cfg


CFG = load_config()
DATA_DIR = os.path.abspath(CFG["data_dir"])
DATA_FILE = os.path.join(DATA_DIR, "family.json")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
SEED_FILE = os.path.join(HERE, "family.seed.json")
LOCK = threading.Lock()


def ensure_data():
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(DATA_FILE) and os.path.exists(SEED_FILE):
        shutil.copyfile(SEED_FILE, DATA_FILE)


def safe_join(root, rel):
    rel = urllib.parse.unquote(rel).replace("\\", "/").lstrip("/")
    full = os.path.abspath(os.path.join(root, rel))
    if full != root and not full.startswith(root + os.sep):
        return None
    return full


class Handler(BaseHTTPRequestHandler):
    server_version = "FamilyTree/" + VERSION

    def log_message(self, fmt, *args):  # тихо
        pass

    def send_bytes(self, data, ctype, code=200, cache=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, obj, code=200):
        self.send_bytes(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8", code)

    def send_file(self, path, cache=False):
        if not path or not os.path.isfile(path):
            return self.send_json({"error": "not found"}, 404)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(path, "rb") as f:
            self.send_bytes(f.read(), ctype, cache=cache)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        p = url.path
        if p == "/api/data":
            with LOCK:
                with open(DATA_FILE, encoding="utf-8") as f:
                    data = json.load(f)
            return self.send_json({"data": data, "data_dir": DATA_DIR, "version": VERSION})
        if p == "/api/version":
            return self.send_json({"version": VERSION})
        if p.startswith("/photos/"):
            return self.send_file(safe_join(DATA_DIR, p[len("/photos/"):]), cache=True)
        if p == "/":
            p = "/index.html"
        return self.send_file(safe_join(WEB, p))

    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if url.path == "/api/save":
            try:
                data = json.loads(body.decode("utf-8"))
                assert isinstance(data.get("people"), dict) and isinstance(data.get("families"), list)
            except Exception as e:  # noqa: BLE001
                return self.send_json({"ok": False, "error": "bad data: %s" % e}, 400)
            with LOCK:
                os.makedirs(BACKUP_DIR, exist_ok=True)
                if os.path.exists(DATA_FILE):
                    stamp = time.strftime("%Y%m%d-%H%M%S")
                    shutil.copyfile(DATA_FILE, os.path.join(BACKUP_DIR, "family-%s.json" % stamp))
                    olds = sorted(os.listdir(BACKUP_DIR))
                    for old in olds[:-50]:  # тримаємо 50 останніх копій
                        try:
                            os.remove(os.path.join(BACKUP_DIR, old))
                        except OSError:
                            pass
                tmp = DATA_FILE + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=1)
                os.replace(tmp, DATA_FILE)
            return self.send_json({"ok": True, "saved": time.strftime("%H:%M:%S")})
        if url.path == "/api/upload":
            name = urllib.parse.unquote(self.headers.get("X-File-Name") or "photo.jpg")
            name = "".join(c for c in os.path.basename(name) if c not in '<>:"/\\|?*').strip() or "photo.jpg"
            folder = os.path.join(DATA_DIR, "uploads")
            os.makedirs(folder, exist_ok=True)
            base, ext = os.path.splitext(name)
            target, n = os.path.join(folder, name), 1
            while os.path.exists(target):
                n += 1
                target = os.path.join(folder, "%s (%d)%s" % (base, n, ext))
            with open(target, "wb") as f:
                f.write(body)
            return self.send_json({"ok": True, "file": "uploads/" + os.path.basename(target)})
        if url.path == "/api/shutdown":
            self.send_json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return None
        return self.send_json({"error": "not found"}, 404)


def port_busy(port):
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main():
    url = "http://127.0.0.1:%d/" % PORT
    no_browser = "--no-browser" in sys.argv
    if port_busy(PORT):  # уже запущено: просто відкриваємо сторінку
        if not no_browser:
            webbrowser.open(url)
        return
    ensure_data()
    httpd = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    if not no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    httpd.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 — pythonw не має консолі, пишемо в лог
        import traceback
        with open(os.path.join(HERE, "error.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + traceback.format_exc() + "\n")
        raise
