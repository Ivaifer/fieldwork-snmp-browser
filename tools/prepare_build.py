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
from fieldwork import __version__
import hashlib
import importlib.metadata
import subprocess

catalog,_=compile_catalog()
if catalog.doc["problems"]:
    raise SystemExit("\n".join(catalog.doc["problems"]))
catalog.doc["locations"]={k:Path(v).name for k,v in catalog.doc["locations"].items()}
for module in catalog.doc["base"]:
    record=catalog.doc.get("records",{}).get(module)
    if record:
        record["path"]=record["original"]=catalog.doc["locations"][module]
    for issue in catalog.doc.get("issues",{}).get(module,[]):
        issue["file"]=Path(issue["file"]).name
        issue["searched"]=["assets/mibs"]
from fieldwork.mib_library import ModuleLibrary
catalog.doc["warnings"]=[str(ModuleLibrary.problem_text(i)) for values in catalog.doc.get("issues",{}).values() for i in values
    if i["kind"]=="semantic" and i["module"] in catalog.doc["base"]]
(ASSETS/"catalog.json").write_text(json.dumps(catalog.doc,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
if sys.platform == "win32":
    from PyInstaller.utils.win32.versioninfo import VSVersionInfo,FixedFileInfo,StringFileInfo,StringTable,StringStruct,VarFileInfo,VarStruct
    version=tuple(map(int,__version__.split(".")))+(0,)
    resource=VSVersionInfo(ffi=FixedFileInfo(filevers=version,prodvers=version,mask=0x3f,flags=0,OS=0x40004,fileType=1,subtype=0,date=(0,0)),
        kids=[StringFileInfo([StringTable("040904B0",[StringStruct("FileDescription","Fieldwork SNMP Browser"),
            StringStruct("FileVersion",__version__),StringStruct("ProductVersion",__version__),
            StringStruct("ProductName","Fieldwork SNMP Browser"),StringStruct("OriginalFilename","Fieldwork.exe")])]),
            VarFileInfo([VarStruct("Translation",[1033,1200])])])
    (ASSETS/"Fieldwork.version").write_text(str(resource),encoding="utf-8")
inputs=sorted([*(ROOT/"fieldwork").rglob("*.py"),*(ASSETS/"i18n").glob("*.json"),ROOT/"requirements-lock.txt",ROOT/"requirements-linux-lock.txt",ROOT/"Fieldwork.spec",ROOT/"tools/prepare_build.py"])
fingerprint=hashlib.sha256("\n".join(p.relative_to(ROOT).as_posix()+":"+hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs).encode()).hexdigest()
try:commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
except (OSError,subprocess.CalledProcessError):commit="source archive"
info={"version":__version__,"commit":commit,"source_sha256":fingerprint,
      "dependencies":{name:importlib.metadata.version(name) for name in ("pysnmp","pyasn1","pysmi","cryptography","PySide6-Essentials")}}
(ASSETS/"build-info.json").write_text(json.dumps(info,indent=2),encoding="utf-8")
app=QApplication([])
if not mark(128).pixmap(128,128).save(str(ASSETS/"fieldwork.ico"),"ICO"):
    raise SystemExit("Qt could not write the application icon.")
if not mark(256).pixmap(256,256).save(str(ASSETS/"fieldwork.png"),"PNG"):
    raise SystemExit("Qt could not write the Linux application icon.")
print(f"Prepared {len(catalog.modules)} modules, {len(catalog.nodes)} objects.")

