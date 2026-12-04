from fieldwork.i18n import t, explain
import argparse
from pathlib import Path
import sys
from PySide6.QtCore import QLockFile,Qt
from fieldwork.i18n import set_language,system_language
from PySide6.QtWidgets import QApplication,QMessageBox

from fieldwork.storage import StateStore
from fieldwork.window import Window
from fieldwork import __version__
from fieldwork.platform_support import workspace_directory, linux_key
from fieldwork.setup import load_startup_state


def main():
    parser=argparse.ArgumentParser(description="Fieldwork SNMP Browser")
    parser.add_argument("--data-dir",type=Path,help="Directory containing this workspace")
    args=parser.parse_args()
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs,True)
    app=QApplication(sys.argv[:1])
    set_language(system_language())
    app.setApplicationName("Fieldwork SNMP")
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    root=(Path(sys.executable) if getattr(sys,"frozen",False) else Path(__file__)).resolve().parent
    store=StateStore(args.data_dir or workspace_directory(root))
    try:
        store.root.mkdir(parents=True,exist_ok=True)
        if sys.platform == "linux":
            store.root.chmod(0o700)
        lock=QLockFile(str(store.root/"workspace.lock"))
        if not lock.tryLock(0):
            raise OSError(t('error.workspace_lock'))
        if sys.platform == "linux":
            linux_key(create=not store.path.exists())
        state=load_startup_state(store)
    except (OSError,ValueError) as exc:
        QMessageBox.critical(None,t("app.name"),str(explain(exc)))
        return 1
    window=Window(store,state)
    window.show()
    return app.exec()


if __name__=="__main__":
    raise SystemExit(main())

