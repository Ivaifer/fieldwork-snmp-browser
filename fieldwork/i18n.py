"""Resource lookup and live rebinding. Device/MIB data never enters the translation catalog."""
import ctypes
import json
import locale
import os
import sys
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent / "assets" / "i18n"
CATALOGS = {p.stem:json.loads(p.read_text("utf-8")) for p in ROOT.glob("*.json")}
language = "en"
qt_translator = None


def system_language():
    if sys.platform == "win32":
        try:
            tag = locale.windows_locale[ctypes.windll.kernel32.GetUserDefaultUILanguage()]
        except (AttributeError,KeyError,OSError):
            tag = locale.getlocale()[0] or "en"
    else:
        tag = next((os.environ[name] for name in ("LC_ALL", "LC_MESSAGES", "LANG") if os.environ.get(name)),
                   locale.getlocale()[0] or "en")
        if tag not in ("C", "POSIX", "C.UTF-8", "C.utf8") and os.environ.get("LANGUAGE"):
            for preferred in os.environ["LANGUAGE"].split(":"):
                code = preferred.replace("-", "_").split("_")[0].split(".")[0].lower()
                if code in CATALOGS:
                    return code
    code = tag.replace("-","_").split("_")[0].split(".")[0].lower()
    return code if code in CATALOGS else "en"


class Phrase(str):
    def __new__(cls,key,params):
        template = CATALOGS[language].get(key,CATALOGS["en"][key])
        values = {k:render(v) if isinstance(v,(dict,Phrase)) else v for k,v in params.items()}
        item = super().__new__(cls,template.format(**values))
        item.key,item.params = key,params
        return item

    def __reduce__(self):
        # Worker snapshots must retain the resource key and nested parameters.
        return Phrase,(self.key,self.params)


def t(key,**params):
    return Phrase(key,params)


def pack(value):
    if isinstance(value,Phrase):
        return {"message":value.key,"params":{k:pack(v) for k,v in value.params.items()}}
    return value


def render(value):
    if isinstance(value,Phrase):
        return str(t(value.key,**value.params))
    if isinstance(value,dict) and "message" in value:
        return str(t(value["message"],**value.get("params",{})))
    return value


def explain(error):
    if error.args and isinstance(error.args[0],Phrase):
        return error.args[0]
    return t("error.system" if isinstance(error,OSError) else "error.invalid_data",detail=str(error))


def header(key):
    resource = "col."+re.sub("[^a-z0-9]+","_",key.lower())
    return t(resource) if resource in CATALOGS["en"] else key


def bind(widget,setter,value):
    props=getattr(widget,"_language_properties",None)
    if props is None:
        widget._language_properties=props={}
    props[setter]=value
    getattr(widget,setter)(render(value))
    return widget


def set_language(code):
    global language,qt_translator
    from PySide6.QtCore import QLibraryInfo,QLocale,QTranslator
    from PySide6.QtWidgets import QApplication
    language = code if code in CATALOGS else "en"
    app=QApplication.instance()
    if not app:
        return
    if qt_translator:
        app.removeTranslator(qt_translator)
        qt_translator=None
    QLocale.setDefault(QLocale(language))
    if language!="en":
        translator=QTranslator(app)
        directory=QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if translator.load("qtbase_"+language,directory):
            app.installTranslator(translator)
            qt_translator=translator


def refresh_widget(widget):
    for setter,value in getattr(widget,"_language_properties",{}).items():
        getattr(widget,setter)(render(value))
    choice_keys=getattr(widget,"_choice_keys",None)
    if choice_keys:
        from PySide6.QtCore import QSignalBlocker
        with QSignalBlocker(widget):
            for i,value in enumerate(choice_keys):
                widget.setItemText(i,render(value))

