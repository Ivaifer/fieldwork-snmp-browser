# PyInstaller onedir keeps the Qt/PySide shared libraries replaceable.
import sys
from pathlib import Path
import PySide6
import pysnmp
from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH)
qt = Path(PySide6.__file__).parent
mibs = Path(pysnmp.__file__).parent / "smi" / "mibs"
dynamic_mibs = [(str(path), str(Path("pysnmp/smi/mibs") / path.relative_to(mibs).parent))
                for path in mibs.rglob("*.py")]
windows = sys.platform == "win32"
runtime_dlls = [(str(p), ".") for pattern in ("msvcp140*.dll","vcruntime140*.dll","concrt140.dll")
                for p in qt.glob(pattern)] if windows else []
a = Analysis([str(root / "run.py")], pathex=[str(root)], binaries=runtime_dlls,
             datas=[(str(root/"assets"),"assets"),*dynamic_mibs,*collect_data_files("lark")],
             hiddenimports=["pysnmp.smi.mibs","pysnmp.smi.mibs.instances","pysnmp.smi.exval",
                            "pysnmp.proto.rfc1902","pysnmp.proto.rfc1905","pysnmp.smi.indices","pysnmp.proto.secmod.rfc2786"] + ([] if windows else ["secretstorage", "jeepney.io.blocking"]),
             excludes=["tkinter","PyQt5","PyQt6","PySide6.QtQml","PySide6.QtQuick","unittest"],
             noarchive=False)
# Qt Widgets uses the raster paint engine. Omit the unused software OpenGL driver.
a.binaries = [entry for entry in a.binaries if Path(entry[0]).name.lower() != "opengl32sw.dll"]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Fieldwork",
          console=False, upx=False, **({"icon": str(root/"assets/fieldwork.ico"),
          "version": str(root/"assets/Fieldwork.version"), "uac_admin": False} if windows else {}))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Fieldwork")

