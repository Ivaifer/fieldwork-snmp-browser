"""Build the offline catalog and application icon from repository sources."""
import json
import os
from pathlib import Path
import sys
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from PySide6.QtWidgets import QApplication
from fieldwork.mibs import compile_catalog, ASSETS
from fieldwork.style import mark

catalog,_=compile_catalog()
if catalog.doc["problems"]:
    raise SystemExit("\n".join(catalog.doc["problems"]))
catalog.doc["locations"]={k:Path(v).name for k,v in catalog.doc["locations"].items()}
for module in catalog.doc["base"]:
    record=catalog.doc.get("records",{}).get(module)
    if record:
        record["path"]=record["original"]=catalog.doc["locations"][module]
(ASSETS/"catalog.json").write_text(json.dumps(catalog.doc,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
app=QApplication([])
if not mark(128).pixmap(128,128).save(str(ASSETS/"fieldwork.ico"),"ICO"):
    raise SystemExit("Qt could not write the application icon.")
print(f"Prepared {len(catalog.modules)} modules, {len(catalog.nodes)} objects.")

