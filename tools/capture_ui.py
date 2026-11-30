"""Capture the rendered Qt widgets using actual SNMP4J responses."""
import os
if os.name == "nt":
    os.environ.setdefault("QT_QPA_PLATFORM","windows")
import sys
import tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tests.test_ui import application,wait
from tests.peer import Peer,compile_peer
from fieldwork.storage import StateStore
from fieldwork.window import Window
from fieldwork.comparison import ComparisonDialog
from fieldwork.polling import PollDialog
from fieldwork.mib_manager import MibManager
from PySide6.QtCore import Qt

app=application()
compile_peer()
peer=Peer(count=30)
dest=ROOT/"docs"/"screenshots"
dest.mkdir(parents=True,exist_ok=True)
with tempfile.TemporaryDirectory() as tmp:
    w=Window(StateStore(tmp),{"language":"en"})
    try:
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen,True)
        w.resize(1840,1080)
        w.show()
        app.processEvents()
        s=w.session()
        s.form.port.setValue(peer.port)
        s.oid.setText("1.3.6.1.2.1.1")
        s.op.setCurrentText("BULK WALK")
        s.go.click()
        wait(lambda:s.task is None)
        assert len(s.results.model.rows)==7,s.status.text()
        s.results.view.setCurrentIndex(s.results.proxy.index(0,6))
        s.results.view.horizontalScrollBar().setValue(0)
        w.grab().save(str(dest/"browser-en.png"))
        w.change_language("ru")
        app.processEvents()
        w.grab().save(str(dest/"browser-ru.png"))
        w.navigate(1)
        s.go.click()
        wait(lambda:s.task is None)
        assert len(s.table.model.rows)==4
        w.state["theme"]="Dark"
        w.apply_theme()
        app.processEvents()
        w.grab().save(str(dest/"table-ru-dark.png"))
        w.navigate(4)
        w.diag.pages.setCurrentIndex(1)
        w.flush()
        w.diag.packets.view.selectRow(0)
        app.processEvents()
        w.grab().save(str(dest/"packets-ru-dark.png"))
        w.navigate(0)
        w.state["theme"]="Light"
        w.apply_theme()
        oid="1.3.6.1.2.1.2.2.1.10"
        s.oid.setText(oid)
        s.op.setCurrentText("BULK WALK")
        s.go.click()
        wait(lambda:s.task is None)
        s.tracker=PollDialog(s)
        s.tracker.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen,True)
        poll=s.open_poll(oid+".1")
        poll.resize(1060,680)
        poll.interval.setValue(1)
        poll.mode.setCurrentIndex(1)
        for i,value in enumerate((813642,828610,848042,866872,876404,890242,914620,934210)):
            peer.sample(value,846312+100*i,20)
            if i==0:
                poll.start.click()
            wait(lambda:len(poll.grid.model.rows)>i)
        poll.stop.click()
        assert all(r["_rate"]>0 for r in poll.grid.model.rows[1:])
        app.processEvents()
        assert poll.grab().save(str(dest/"polling-ru.png"))
        poll.close()
        s.go.click()
        wait(lambda:s.task is None)
        w.comparison=ComparisonDialog(w)
        w.comparison.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen,True)
        comp=w.open_comparison()
        comp.resize(1180,595)
        comp.only.setChecked(False)
        comp.go.click()
        wait(lambda:comp.task is None)
        assert len(comp.rows)==4 and sum(r["_kind"]=="changed" for r in comp.rows)==1
        app.processEvents()
        assert comp.grab().save(str(dest/"compare-ru.png"))
        comp.close()
        w.state["theme"]="Light"
        w.apply_theme()
        w.change_language("en")
        w.manager=MibManager(w)
        manager=w.manager
        manager.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen,True)
        manager.resize(1240,760)
        manager.grid.view.setColumnHidden(5,True)
        manager.show()
        manager.search.setText("SNMP-")
        app.processEvents()
        proxy=manager.grid.proxy
        index=next(proxy.index(i,0) for i in range(proxy.rowCount()) if proxy.index(i,0).data()=="SNMP-USER-BASED-SM-MIB")
        manager.grid.view.setCurrentIndex(index)
        manager.grid.view.scrollTo(index)
        app.processEvents()
        assert "SNMP-USER-BASED-SM-MIB" in manager.detail.toPlainText()
        imports=manager.detail.document().find("IMPORTS")
        manager.detail.verticalScrollBar().setValue(imports.blockNumber())
        app.processEvents()
        assert manager.grab().save(str(dest/"mib-manager-en.png"))
        w.change_language("ru")
        app.processEvents()
        assert "SNMP-USER-BASED-SM-MIB" in manager.detail.toPlainText()
        imports=manager.detail.document().find("IMPORTS")
        manager.detail.verticalScrollBar().setValue(imports.blockNumber())
        app.processEvents()
        assert manager.grab().save(str(dest/"mib-manager-ru.png"))
        manager.close()
    finally:
        w.close()
        peer.close()
print("Rendered eight application views using independent SNMP4J responses and the real MIB library.")

