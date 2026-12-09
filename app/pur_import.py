"""Read PureRef 2.1 boards without opening or updating the source file."""

from contextlib import closing, contextmanager
import base64
from pathlib import Path
import mmap
import sqlite3

from i18n import tr
import struct
import tempfile

from PySide6.QtCore import QByteArray, QDataStream
from PySide6.QtGui import QColor, QPainterPath


SQLITE_MAGIC = b"SQLite format 3\0"
IDENTITY = [1, 0, 0, 0, 1, 0, 0, 0, 1]


@contextmanager
def sqlite_copy(source):
    with tempfile.TemporaryDirectory(prefix="lopa-import-") as temp:
        output = Path(temp) / "board.sqlite"
        with source.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            if data[:16] == SQLITE_MAGIC:
                database = source
            else:
                offset = struct.unpack_from(">Q", data, 14)[0]
                if data[offset:offset + 16] != SQLITE_MAGIC:
                    offset = data.find(SQLITE_MAGIC)
                if offset < 1:
                    raise ValueError(tr("Цей формат .pur не підтримується. Підтримується PureRef 2.1."))
                page = struct.unpack_from(">H", data, offset + 16)[0]
                if page == 1:
                    page = 65536
                count = struct.unpack_from(">I", data, offset + 28)[0]
                if not 512 <= page <= 65536 or offset != page * count:
                    raise ValueError(tr("Не вдалося прочитати структуру .pur."))
                tail = len(data) - offset
                head = (tail + page - 1) // page * page
                if head > offset:
                    raise ValueError(tr("Некоректні розміри .pur."))
                with output.open("wb") as restored:
                    restored.write(data[offset:])
                    restored.write(bytes(head - tail))
                    for start in range(head, offset, 4 * 1024 * 1024):
                        restored.write(data[start:min(start + 4 * 1024 * 1024, offset)])
                database = output
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            yield conn


def raw(value):
    return (value.encode("latin1") if isinstance(value, str) else value) or b""


def encoded(value):
    return base64.b64encode(value).decode("ascii")


def matrix(value):
    blob = raw(value)
    return list(struct.unpack_from(">9d", blob, 5)) if len(blob) == 77 else IDENTITY.copy()


def variant_payload(value, typename):
    payload = raw(value)
    if len(payload) >= 9:
        length = int.from_bytes(payload[5:9], "big")
        if payload[9:9 + length].rstrip(b"\0") == typename:
            return payload[9 + length:]
    return b""


def drawing_strokes(value):
    payload = variant_payload(value, b"QList<GraphicsDrawItem::Stroke>")
    if len(payload) < 4:
        return []
    stream = QDataStream(QByteArray(payload))
    count = stream.readUInt32()
    if not 0 <= count <= 100000:
        return []
    strokes = []
    for _ in range(count):
        stream.readUInt8()
        color = QColor()
        stream >> color
        width = stream.readDouble()
        start = stream.device().pos()
        path = QPainterPath()
        stream >> path
        end = stream.device().pos()
        if stream.status() != QDataStream.Status.Ok or not color.isValid() or not 0 < width < 100000:
            return []
        strokes.append({"color": color.name(QColor.NameFormat.HexArgb), "width": width,
                        "path": encoded(payload[start:end])})
        stream.skipRawData(20)
    return strokes


def read_pur(source, progress=lambda text: None):
    source = Path(source)
    progress(tr("Читання дошки PureRef…"))
    with sqlite_copy(source) as conn:
        version = conn.execute("select application_version from metadata limit 1").fetchone()[0]
        if not str(version).startswith("2.1."):
            raise ValueError(tr("Версія PureRef {version} поза перевіреним форматом 2.1.", version=version))
        assets = {}
        missing = []
        for row in conn.execute("select id,width,height,source,format,data from images"):
            data = row["data"]
            if not data:
                candidate = Path(row["source"] or "")
                if not candidate.is_absolute():
                    candidate = source.parent / candidate
                try:
                    data = candidate.read_bytes() if candidate.is_file() else None
                except OSError:
                    data = None
            ident = str(row["id"])
            if not data:
                missing.append(ident)
            assets[ident] = {"data": data, "w": row["width"], "h": row["height"],
                             "format": row["format"], "source": row["source"]}
        tables = {
            "image": {row["id"]: row for row in conn.execute("select * from items_images")},
            "note": {row["id"]: row for row in conn.execute("select * from items_notes")},
            "drawing": {row["id"]: row for row in conn.execute("select * from items_drawings")},
            "group": {row["id"]: row for row in conn.execute("select * from items_groups")},
        }
        cards = []
        skipped = []
        for row in conn.execute("select * from items order by z,id"):
            ident = row["id"]
            entry = {"id": str(ident), "parent": str(row["parent"]) if row["parent"] >= 0 else None,
                     "name": row["name"] or "", "matrix": matrix(row["transform"]),
                     "z": row["z"], "opacity": row["opacity"], "locked": bool(row["locked"])}
            if ident in tables["image"]:
                image = tables["image"][ident]
                entry.update(type="image", asset=str(image["image"]),
                             image_matrix=matrix(image["image_transform"]),
                             clip=encoded(variant_payload(image["image_bounds"], b"QPainterPath")))
            elif ident in tables["note"]:
                note = tables["note"][ident]
                size = raw(note["fixed_size"])
                entry.update(type="note", html=note["text"] or "", background=note["background_color"],
                             size=list(struct.unpack_from(">2d", size, 5)) if len(size) == 21 else [-1, -1])
            elif ident in tables["drawing"]:
                strokes = drawing_strokes(tables["drawing"][ident]["strokes"])
                if not strokes:
                    skipped.append(str(ident))
                entry.update(type="drawing", strokes=strokes)
            else:
                entry.update(type="group")
            cards.append(entry)
    lopa = next((item["id"] for item in cards if item["type"] == "image" and
                 "lopa" in item["name"].casefold()), None)
    return {"version": 1, "title": source.stem, "items": cards, "assets": assets, "lopa": lopa,
            "links": [], "color": "#46d8a2", "missing": missing, "skipped_drawings": skipped}
