"""Capture real rendered repair workflows with loopback SNMP traffic."""
import os
os.environ["QT_QPA_PLATFORM"]="windows"
from pathlib import Path
import shutil
import sys
import tempfile
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from PySide6.QtCore import Qt
from unittest.mock import patch
from pysnmp.proto import rfc1902 as smi
from fieldwork.storage import StateStore
from fieldwork.window import Window
from fieldwork.domain import oid_parts
from tests.audit_support import FaultAgent
from tests.test_ui import application,wait

app=application();dest=ROOT/"docs/verification/v0.1.1/screenshots";dest.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);window=Window(StateStore(root/"workspace"),{"language":"en"})
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen,True);window.resize(1840,1080);window.show()
    agent=FaultAgent(lambda *_:None);window.bridge.submit(agent.start()).result(timeout=5)
    try:
        session=window.session();session.form.port.setValue(agent.port);session.form.timeout.setValue(.1)
        session.oid.setText("1.3.6.1.4.1.49791.100");session.op.setCurrentText("SET")
        with patch("fieldwork.browser.edit_bindings",return_value=[("1.3.6.1.4.1.49791.100","INTEGER","9")]):session.go.click()
        wait(lambda:session.task is None)
        assert window.history[-1]["outcome"]=="unknown"
        app.processEvents();window.grab().save(str(dest/"unknown-set-en.png"))
        window.change_language("ru");app.processEvents();window.grab().save(str(dest/"unknown-set-ru.png"))
        agent.requests.clear();base=oid_parts("1.3.6.1.4.1.49791.100")
        agent.handler=lambda a,m,p,d:a.reply(m,p,d,[(base+(1,),smi.Integer32(7))] if len(a.requests)==1 else [])
        session.op.setCurrentText("BULK WALK");session.go.click();wait(lambda:session.task is None)
        assert not window.history[-1]["complete"]
        app.processEvents();window.grab().save(str(dest/"incomplete-walk-ru.png"))
        sources=root/"sources";sources.mkdir()
        for path in (ROOT/"tests/fixtures/audit").glob("*.mib"):shutil.copyfile(path,sources/path.name)
        shutil.copyfile(ROOT/"tests/fixtures/remediation/AUDIT-EXT.mib",sources/"AUDIT-EXT.mib")
        window.load_mibs([sources/"AUDIT-EXT.mib"]);wait(lambda:window.mib_job is None,30)
        window.change_language("en")
        session.vertical.setSizes([350,530]);session.lower.setSizes([1300,300])
        session.inspect(window.catalog.by_name["AUDIT-EXT::auditCaps"])
        app.processEvents();window.grab().save(str(dest/"conformance-en.png"))
        for module,kind in (("REPAIR-A","INTEGER"),("REPAIR-B","OCTET STRING")):
            (sources/(module+".mib")).write_text(f'''{module} DEFINITIONS ::= BEGIN
IMPORTS enterprises, OBJECT-TYPE FROM SNMPv2-SMI;
root OBJECT IDENTIFIER ::= {{ enterprises 49791 }}
conflict OBJECT-TYPE SYNTAX {kind} MAX-ACCESS read-only STATUS current
DESCRIPTION "Original test definition." ::= {{ root 100 }}
END''',encoding="utf-8")
        window.load_mibs([sources/"REPAIR-A.mib",sources/"REPAIR-B.mib"]);wait(lambda:window.mib_job is None,30)
        window.change_language("ru");window.manage_mibs();manager=window.manager
        manager.resize(1660,850);manager.grid.view.setColumnHidden(5,True);manager.search.setText("REPAIR-")
        manager.tabs.setCurrentIndex(1);manager.split.setSizes([620,80]);app.processEvents()
        manager.log.verticalScrollBar().setValue(manager.log.verticalScrollBar().maximum());app.processEvents()
        manager.grab().save(str(dest/"mib-conflict-ru.png"))
        manager.change_validation(1);wait(lambda:window.mib_job is None,30);app.processEvents()
        manager.log.verticalScrollBar().setValue(manager.log.verticalScrollBar().maximum());app.processEvents()
        manager.grab().save(str(dest/"mib-compatibility-ru.png"))
        print("Captured 6 real Qt repair views.")
    finally:
        window.bridge.loop.call_soon_threadsafe(agent.close);window.close();app.processEvents()
