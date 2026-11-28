"""Use a separate Qt process for each DPR; inspect control bounds on all six pages."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
def inspect(dpr, language):
    os.environ["QT_QPA_PLATFORM"]="offscreen"
    os.environ["QT_SCALE_FACTOR"]=str(dpr)
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QComboBox,QLabel,QPushButton,QCheckBox
    from fieldwork.widgets import Grid,edit_bindings
    from fieldwork.storage import StateStore
    from fieldwork.window import Window
    from tests.test_ui import application
    app=application()
    failures=[]
    checked=0
    def check(widget, font, view):
        nonlocal checked
        checked+=1
        app.processEvents()
        if widget.width()*dpr>2560 or widget.height()*dpr>1440:
            failures.append([font,view,"window",widget.width(),widget.height()])
        for grid in widget.findChildren(Grid):
            if not grid.isVisible():
                continue
            header=grid.view.horizontalHeader()
            for i,key in enumerate(grid.model.columns):
                caption=grid.model.caption(key)
                if not header.isSectionHidden(i) and header.fontMetrics().horizontalAdvance(caption)+8>header.sectionSize(i):
                    failures.append([font,view,"column",str(caption),header.sectionSize(i)])
        for checkbox in widget.findChildren(QCheckBox):
            if checkbox.isVisible() and checkbox.sizeHint().width()>checkbox.width()+2:
                failures.append([font,view,"checkbox",checkbox.text(),checkbox.width()])
        for control in widget.findChildren(QLabel):
            if not control.isVisible() or control.wordWrap() or not control.text() or "<" in control.text():
                continue
            if control.fontMetrics().horizontalAdvance(control.text())>control.contentsRect().width()+2:
                failures.append([font,view,"label",control.text(),control.width()])
        for button in widget.findChildren(QPushButton):
            if button.isVisible() and button.fontMetrics().horizontalAdvance(button.text())>button.contentsRect().width()+2:
                failures.append([font,view,"button",button.text(),button.width()])

    def modal(open_dialog, font, view):
        def inspect_window():
            dialog=app.activeModalWidget()
            try:
                if view=="USM":
                    for choice in dialog.findChildren(QComboBox):
                        if choice.findData("authPriv")>=0:
                            choice.setCurrentIndex(choice.findData("authPriv"))
                check(dialog,font,view)
            finally:
                dialog.reject()
        QTimer.singleShot(0,inspect_window)
        open_dialog()

    with tempfile.TemporaryDirectory() as tmp:
        w=Window(StateStore(tmp),{"language":language})
        try:
            w.show()
            for font in (15,16,20,24):
                w.state["font_size"]=font
                w.apply_theme()
                w.resize(int(2560/dpr)-12,int(1440/dpr)-50)
                for page in range(6):
                    w.navigate(page)
                    if page==0:
                        s=w.session()
                        s.form.version.setCurrentText("v3")
                        s.form.level.setCurrentText("authPriv")
                    check(w,font,page)
                    if page==0:
                        previous=s.op.currentText()
                        s.op.setCurrentText("SET")
                        check(w,font,"SET policy and readback")
                        s.op.setCurrentText(previous)
                    if page==4:
                        for i in (1,2):
                            w.diag.pages.setCurrentIndex(i)
                            check(w,font,("packets","engines")[i-1])
                        w.diag.pages.setCurrentIndex(0)
                w.manage_mibs()
                check(w.manager,font,"MIB Manager")
                w.manager.accept()
                modal(w.manager.directories,font,"MIB directories")
                modal(lambda:w.manager.confirm("remove",{"SNMP-USER-BASED-SM-MIB"},{"VENDOR-SECURITY-MIB"}),font,"MIB confirmation")
                from PySide6.QtWidgets import QInputDialog
                from fieldwork.i18n import t
                modal(lambda:QInputDialog.getItem(w,t("mib.resolve"),t("mib.provider",oid="1.3.6.1.4.1.49791.100"),
                    ["REPAIR-A::conflict","REPAIR-B::conflict"],0,False),font,"OID provider")
                poll=w.session().open_poll("1.3.6.1.2.1.2.2.1.10.1")
                check(poll,font,"Polling")
                poll.close()
                compare=w.open_comparison()
                for mode,name in enumerate(("Compare snapshots","Compare connections")):
                    compare.mode.setCurrentIndex(mode)
                    check(compare,font,name)
                compare.close()
                modal(w.receiver.edit_users,font,"USM")
                modal(lambda:edit_bindings(w,[("1.3.6.1.2.1.1.5.0","OCTET STRING","test")]),font,"SET")
        finally:
            w.close()
    return {"dpr":dpr,"language":language,"font_dip":[15,16,20,24],"checked":checked,"pages":6,"extra_views":["packets","engines","MIB Manager","USM","SET","Polling","Compare snapshots","Compare connections","MIB directories","MIB confirmation","SET policy and readback","OID provider"],"issues":failures}

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--dpr",type=float)
    parser.add_argument("--language",choices=("ru","en"),default="ru")
    args=parser.parse_args()
    if args.dpr:
        print(json.dumps(inspect(args.dpr,args.language)))
    else:
        results=[]
        for scale in (1,1.25,1.5,2):
            for language in ("ru","en"):
                output=subprocess.check_output([sys.executable,__file__,"--dpr",str(scale),"--language",language])
                results.append(json.loads(output))
        out=ROOT/".qa"/"layout.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(results,ensure_ascii=False,indent=2),"utf-8")
        print([(r["dpr"],r["language"],len(r["issues"])) for r in results])
        sys.exit(int(any(r["issues"] for r in results)))

