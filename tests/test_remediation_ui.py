"""Real Qt repair workflows, backed by loopback UDP rather than fabricated results."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtTest import QTest
from pysnmp.proto.api import v2c
from pysnmp.proto import rfc1902 as smi
from fieldwork.window import Window
from fieldwork.storage import StateStore
from fieldwork import i18n
from fieldwork.domain import oid_parts
from tests import test_ui as ui
from tests.audit_support import FaultAgent
from tests.peer import compile_peer,Peer,ROOT

BASE=oid_parts("1.3.6.1.4.1.49791.100")


class RepairUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ui.application();compile_peer();cls.peer=Peer()

    @classmethod
    def tearDownClass(cls):cls.peer.close()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.store=StateStore(self.root/"workspace")
        self.w=Window(self.store,{"language":"en"});self.w.resize(1650,1050);self.w.show()
        self.agents=[];ui.application().processEvents()

    def tearDown(self):
        for a in self.agents:self.w.bridge.loop.call_soon_threadsafe(a.close)
        if self.w.mib_job:
            self.w.mib_cancel.set();ui.wait(lambda:self.w.mib_job is None,25)
        self.w.close();ui.application().processEvents();self.w.deleteLater();self.tmp.cleanup();i18n.set_language("en")

    def agent(self,handler):
        a=FaultAgent(handler)
        self.w.bridge.submit(a.start()).result(timeout=5)
        self.agents.append(a)
        return a

    def set_request(self,port,timeout=.1):
        s=self.w.session();s.form.port.setValue(port);s.form.timeout.setValue(timeout)
        s.oid.setText("1.3.6.1.4.1.49791.100");s.op.setCurrentText("SET")
        with patch("fieldwork.browser.edit_bindings",return_value=[("1.3.6.1.4.1.49791.100","INTEGER","9")]):s.go.click()
        return s

    def test_unknown_set_history_language_and_explicit_readback(self):
        applied=[]
        def handler(a,m,p,d):
            if p.tagSet==v2c.SetRequestPDU.tagSet:applied.append(9)
            else:a.reply(m,p,d,[(BASE,smi.Integer32(applied[-1]))])
        a=self.agent(handler);s=self.set_request(a.port)
        ui.wait(lambda:s.task is None)
        self.assertEqual(applied,[9]);self.assertIn("Unknown SET outcome",s.status.text())
        self.assertEqual(self.w.history[-1]["outcome"],"unknown")
        self.assertEqual(self.w.history[-1]["attempts"],1)
        self.w.change_language("ru");self.assertIn("неизвестен",s.status.text())
        self.assertTrue(s.readback.isVisible());s.readback.click();ui.wait(lambda:s.task is None)
        self.assertEqual(s.results.model.rows[-1]["_bind"].number,9)
        self.assertEqual(applied,[9]);self.assertEqual(self.w.history[-1]["operation"],"GET")

    def test_stop_set_retains_unknown_outcome_after_cleanup(self):
        sent=[];a=self.agent(lambda *_:sent.append(True));s=self.set_request(a.port,5)
        ui.wait(lambda:bool(sent));s.halt.click();ui.wait(lambda:s.task is None,1)
        self.assertIn("Unknown SET outcome",s.status.text())
        self.assertEqual(self.w.history[-1]["outcome"],"unknown")
        self.assertIsNone(s.client.engine)

    def test_incomplete_walk_rows_snapshot_and_export_metadata(self):
        def handler(a,m,p,d):
            a.reply(m,p,d,[(BASE+(1,),smi.Integer32(7))] if len(a.requests)==1 else [])
        a=self.agent(handler);s=self.w.session();s.form.port.setValue(a.port)
        s.oid.setText("1.3.6.1.4.1.49791.100");s.op.setCurrentText("BULK WALK");s.go.click()
        ui.wait(lambda:s.task is None)
        self.assertIn("Incomplete WALK",s.status.text())
        self.assertEqual(s.results.model.rows[0]["_bind"].number,7)
        self.assertEqual(str(s.results.model.rows[0]["Complete"]),"Incomplete")
        self.assertFalse(self.w.captures[-1].complete)
        self.assertFalse(self.w.history[-1]["complete"])
        self.assertIn("Complete",s.results.model.columns)
        self.assertIn("Reason",self.w.diag.requests.model.columns)
        self.w.change_language("ru")
        self.assertIn("Неполный",s.status.text())
        self.assertEqual(s.results.model.value(s.results.model.rows[0],"Complete"),"Неполный")

    def test_conflict_provider_and_validation_mode_restart(self):
        for module,kind in (("REPAIR-A","INTEGER"),("REPAIR-B","OCTET STRING")):
            (self.root/(module+".mib")).write_text(f'''{module} DEFINITIONS ::= BEGIN
IMPORTS enterprises, OBJECT-TYPE FROM SNMPv2-SMI;
root OBJECT IDENTIFIER ::= {{ enterprises 49791 }}
conflict OBJECT-TYPE SYNTAX {kind} MAX-ACCESS read-only STATUS current
DESCRIPTION "A conflict." ::= {{ root 100 }}
END''',encoding="utf-8")
        self.w.load_mibs([self.root]);ui.wait(lambda:self.w.mib_job is None,30)
        self.w.manage_mibs();m=self.w.manager
        self.assertIn(BASE,self.w.catalog.unresolved)
        with patch("fieldwork.mib_manager.QInputDialog.getItem",return_value=("REPAIR-A::conflict",True)):m.resolve_conflicts()
        self.assertEqual(self.w.catalog.lookup(BASE+(0,)).module,"REPAIR-A")
        m.validation.setCurrentIndex(1);m.validation.activated.emit(1)
        ui.wait(lambda:self.w.mib_job is None,30)
        self.assertEqual(self.w.library.state["validation"],"compatibility")
        self.w.save();state=self.store.load();other=Window(self.store,state)
        try:
            ui.application().processEvents()  # Start the queued restoration import first.
            ui.wait(lambda:other.mib_job is None,30)
            self.assertEqual(other.catalog.lookup(BASE+(0,)).module,"REPAIR-A")
            self.assertEqual(other.library.state["validation"],"compatibility")
        finally:other.close()

    def test_live_sparse_composite_table(self):
        self.w.load_mibs([ROOT/"tests/fixtures/remediation/AUDIT-TABLE.mib"])
        ui.wait(lambda:self.w.mib_job is None,30)
        s=self.w.session();s.form.port.setValue(self.peer.port)
        s.table_oid="AUDIT-TABLE::auditTable";self.w.navigate(1);s.go.click()
        ui.wait(lambda:s.task is None)
        rows=s.table.model.rows
        self.assertEqual([r["Index"] for r in rows],["slot=1, portName=eth1","slot=1, portName=eth2","slot=2, portName=eth1"])
        self.assertNotIn("reading",rows[1]);self.assertEqual(rows[1]["state"],"2")
        self.assertTrue(rows[0]["_tips"]["reading"].endswith(".1.101.116.104.49"))
        self.assertTrue(self.w.history[-1]["complete"])
