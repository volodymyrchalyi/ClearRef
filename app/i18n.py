"""ClearRef interface language and Qt dialog translations."""

from pathlib import Path
import json

from PySide6.QtCore import QCoreApplication, QLocale, QTranslator


folder = Path(__file__).resolve().parent
english = json.loads((folder / "en.json").read_text(encoding="utf-8"))
_language = "uk"
_qt_translator = None


def current_language():
    return _language


def tr(message, **values):
    text = english.get(message, message) if _language == "en" else message
    return text.format(**values) if values else text


def set_language(code):
    global _language, _qt_translator
    _language = code if code in ("uk", "en") else "uk"
    QLocale.setDefault(QLocale("uk_UA" if _language == "uk" else "en_GB"))
    app = QCoreApplication.instance()
    if app is None:
        return
    if _qt_translator is not None:
        app.removeTranslator(_qt_translator)
        _qt_translator = None
    if _language == "uk":
        translator = QTranslator(app)
        if translator.load(str(folder / "qtbase_uk.qm")):
            app.installTranslator(translator)
            _qt_translator = translator
        else:
            translator.deleteLater()
