"""Qt controls exercise the production request path against a separate SNMP4J process."""
import os
import sys
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import json
from pathlib import Path
import string
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt,QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QLabel,QLineEdit,QMessageBox,QPushButton,QStyle,QStyleOptionButton,QWidget
from fieldwork.browser import OPTIONAL_RESULT_COLS, RESULT_COLS
from fieldwork import i18n
from fieldwork.domain import Device
from fieldwork.notifications import ReceiverUsersDialog
from fieldwork.setup import FirstRunDialog,load_startup_state
from fieldwork.storage import StateStore
from fieldwork.widgets import Grid
from fieldwork.window import Window
from tests.peer import IDENTITY,Peer,compile_peer

APP=None


def application():
    global APP
    if APP is None:
        APP=QApplication.instance() or QApplication([])
        if APP.platformName()=="offscreen" and os.name == "nt":
            for name in ("segoeui.ttf","segoeuib.ttf","seguisb.ttf","consola.ttf","consolab.ttf"):
                QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"])/"Fonts"/name))
        APP.setStyle("Fusion")
    return APP


def wait(predicate,timeout=12):
    app=application()
    end=time.monotonic()+timeout
    while not predicate():
        app.processEvents()
        if time.monotonic()>end:
            raise AssertionError("Timed out waiting for UI operation")
        time.sleep(.01)
    app.processEvents()


class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        application()
        compile_peer()
        cls.peer=Peer(count=20000)

    @classmethod
    def tearDownClass(cls):
        cls.peer.close()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=StateStore(self.tmp.name)
        self.w=Window(self.store,{"language":"en"})
        self.w.resize(1550,1000)
        self.w.show()
        application().processEvents()

    def tearDown(self):
        self.w.close()
        application().processEvents()
        self.w.deleteLater()
        self.tmp.cleanup()
        i18n.set_language("en")

    def test_live_language_mid_walk_and_restart(self):
        w=self.w
        s=w.session()
        s.form.port.setValue(self.peer.port)
        s.oid.setText("1.3.6.1.4.1.8072.9999.1")
        s.op.setCurrentText("WALK")
        QTest.mouseClick(s.go,Qt.MouseButton.LeftButton)
        wait(lambda:s.run_count>=2)
        w.navigate(5)
        index=w.settings.language.findData("ru")
        w.settings.language.setCurrentIndex(index)
        w.settings.language.activated.emit(index)
        self.assertEqual(w.nav.tabText(5),"Настройки")
        self.assertEqual(s.go.text(),"Выполнить")
        self.assertEqual(w.diag.pages.tabText(1),"Журнал пакетов")
        self.assertEqual(s.results.model.headerData(4,Qt.Orientation.Horizontal),"Имя")
        self.assertTrue(s.task)
        w.navigate(0)
        QTest.mouseClick(s.halt,Qt.MouseButton.LeftButton)
        wait(lambda:s.task is None)
        self.assertIn("Остановлено",s.status.text())
        # Partial observations are retained, but can never prove removed OIDs.
        self.assertEqual(len(w.captures),1)
        self.assertFalse(w.captures[0].complete)
        self.assertEqual(w.captures[0].reason,"cancelled")
        s.oid.setText("SNMPv2-MIB::sysDescr.0")
        s.op.setCurrentText("GET")
        QTest.mouseClick(s.go,Qt.MouseButton.LeftButton)
        wait(lambda:s.task is None)
        self.assertIn("SNMP4J",s.results.model.rows[-1]["_bind"].value)
        self.assertIn("SNMPv2-MIB::sysDescr",s.results.model.rows[-1]["Name"])
        w.save()
        state=self.store.load()
        self.assertEqual(state["language"],"ru")
        other=Window(self.store,state)
        try:
            self.assertEqual(other.session().go.text(),"Выполнить")
            self.assertEqual(other.session().form.port.value(),self.peer.port)
            other.change_language("en")
            self.assertEqual(other.session().go.text(),"Execute")
            self.assertIn("Completed",other.diag.requests.model.value(other.diag.requests.model.rows[0],"Status"))
        finally:
            other.close()

    def test_table_refresh_sparse_cells_numeric_without_mibs(self):
        w=self.w
        s=w.session()
        s.form.port.setValue(self.peer.port)
        w.navigate(1)
        s.go.click()
        wait(lambda:s.task is None)
        rows=s.table.model.rows
        self.assertEqual(len(rows),4,s.status.text())
        self.assertEqual(rows[0]["ifType"],"ethernetCsmacd (6)")
        self.assertNotIn("ifOperStatus",rows[2])
        self.assertEqual(rows[2]["_tips"]["ifDescr"],"1.3.6.1.2.1.2.2.1.2.3")
        s.table.view.setColumnWidth(1,227)
        s.interval.setValue(1)
        s.auto.setChecked(True)
        wait(lambda:len(w.history)>=2)
        s.auto.setChecked(False)
        self.assertFalse(s.refresh.isActive())
        self.assertEqual(s.table.view.columnWidth(1),227)
        w.navigate(0)
        w.standard_mibs=False
        w.apply_catalog_filters()
        self.assertFalse(w.catalog.nodes)
        s.oid.setText("1.3.6.1.2.1.1.1.0")
        s.op.setCurrentText("GET")
        s.go.click()
        wait(lambda:s.task is None)
        self.assertEqual(s.results.model.rows[-1]["Name"],"")

    def test_browser_tree_actions_and_column_preferences(self):
        w=self.w
        s=w.session()
        s.form.port.setValue(self.peer.port)
        tree=s.tree.tree
        scalar=tree.currentItem()
        self.assertEqual(scalar.text(0),"sysDescr")
        scalar_pos=tree.visualRect(tree.indexFromItem(scalar,0)).center()
        QTest.mouseClick(tree.viewport(),Qt.MouseButton.LeftButton,pos=scalar_pos)
        QTest.mouseDClick(tree.viewport(),Qt.MouseButton.LeftButton,pos=scalar_pos)
        self.assertIsNotNone(s.task)
        wait(lambda:s.task is None)
        self.assertIn("SNMP4J",s.results.model.rows[-1]["_bind"].value)
        self.assertTrue(scalar.icon(1).isNull())

        s.tree.search.setText("IF-MIB::ifTable")
        wait(lambda:bool(tree.findItems("IF-MIB::ifTable",Qt.MatchFlag.MatchExactly)))
        table=tree.findItems("IF-MIB::ifTable",Qt.MatchFlag.MatchExactly)[0]
        self.assertFalse(table.icon(1).isNull())
        icon_pos=tree.visualRect(tree.indexFromItem(table,1)).center()
        QTest.mouseClick(tree.viewport(),Qt.MouseButton.LeftButton,pos=icon_pos)
        wait(lambda:s.task is None)
        self.assertEqual(s.views.currentIndex(),1)
        self.assertEqual(len(s.table.model.rows),4)

        w.navigate(5)
        for name in OPTIONAL_RESULT_COLS:
            w.settings.result_columns[name].click()
            self.assertTrue(s.results.view.isColumnHidden(RESULT_COLS.index(name)))
        self.assertTrue(s.table.view.isColumnHidden(len(s.table.model.columns)-1))
        w.save()
        restored=Window(self.store,self.store.load())
        try:
            restored_session=restored.session()
            for name in OPTIONAL_RESULT_COLS:
                self.assertFalse(restored.settings.result_columns[name].isChecked())
                self.assertTrue(restored_session.results.view.isColumnHidden(RESULT_COLS.index(name)))
        finally:
            restored.close()

    def test_community_visibility_and_snmpv3_labels(self):
        w=self.w
        form=w.session().form
        community=form.community.text()
        reveal=form.community_box.findChild(QPushButton)
        self.assertEqual(form.community.echoMode(),QLineEdit.EchoMode.Password)
        reveal.click()
        self.assertEqual(form.community.displayText(),community)
        reveal.click()
        self.assertEqual(form.community.echoMode(),QLineEdit.EchoMode.Password)
        form.version.setCurrentText("v3")
        form.level.setCurrentIndex(2)
        w.change_language("ru")
        self.assertEqual(form.auth_password.accessibleName(),"Auth Password")
        self.assertEqual(form.priv_password.accessibleName(),"Priv Password")

    def test_oid_bookmarks_menu_and_encrypted_restart(self):
        s=self.w.session()
        s.oid.setText("SNMPv2-MIB::sysDescr.0")
        s.build_tools()
        menu=s.tools_menu.actions()[0].menu()
        with patch("fieldwork.browser.QInputDialog.getText",return_value=("Rack description",True)):
            menu.actions()[0].trigger()
        number="1.3.6.1.2.1.1.1.0"
        self.assertEqual(self.store.load()["bookmarks"][number],"Rack description")
        s.oid.clear()
        s.build_tools()
        s.tools_menu.actions()[0].menu().actions()[-1].trigger()
        self.assertEqual(s.oid.text(),number)
        other=Window(self.store,self.store.load())
        try:
            other.change_language("ru")
            tab=other.session()
            tab.build_tools()
            menu=tab.tools_menu.actions()[0].menu()
            self.assertIn("Заклад",menu.title())
            self.assertIn("Rack description",menu.actions()[-1].text())
            menu.actions()[1].trigger()
            self.assertEqual(self.store.load()["bookmarks"],{})
        finally:
            other.close()

    def test_live_oid_poll_chart_language_and_stop(self):
        peer=Peer()
        try:
            peer.sample(920,1000,50)
            s=self.w.session()
            s.form.port.setValue(peer.port)
            oid="1.3.6.1.2.1.2.2.1.10.1"
            poll=s.open_poll(oid)
            poll.interval.setValue(1)
            poll.start.click()
            wait(lambda:len(poll.grid.model.rows)==1)
            self.assertEqual(poll.grid.model.rows[0]["_number"],920)
            peer.sample(1040,1100,50)
            self.w.change_language("ru")
            self.assertEqual(poll.windowTitle(),str(i18n.t("poll.title")))
            self.assertEqual(poll.grid.model.headerData(3,Qt.Orientation.Horizontal),str(i18n.t("col.rate")))
            s2=self.w.new_session()
            s2.form.port.setValue(self.peer.port)
            s2.go.click()
            wait(lambda:s2.task is None)
            self.assertGreater(s2.run_count,0)
            wait(lambda:len(poll.grid.model.rows)>=2)
            a,b=poll.grid.model.rows[:2]
            self.assertAlmostEqual(b["_rate"]*(b["_at"]-a["_at"]),120)
            poll.mode.setCurrentIndex(1)
            self.assertFalse(poll.chart.grab().isNull())
            peer.sample(2,1200,1199)
            wait(lambda:len(poll.grid.model.rows)>=3)
            last=poll.grid.model.rows[2]
            self.assertIsNone(last["_rate"])
            self.assertTrue(last["_break"])
            self.assertEqual(last["Type"],"Counter32")
            poll.stop.click()
            count=len(poll.grid.model.rows)
            QTest.qWait(1150)
            self.assertEqual(len(poll.grid.model.rows),count)
            self.w.change_language("en")
            self.assertEqual(poll.grid.model.value(last,"Status"),str(i18n.t("poll.discontinuity")))
            poll.close()
            self.w.save()
            self.assertEqual(self.store.load()["sessions"][0]["poll_settings"]["interval"],1)
            s.open_poll("1.3.6.1.2.1.1.1.0")
            self.assertFalse(poll.grid.model.rows)
            poll.start.click()
            wait(lambda:bool(poll.grid.model.rows))
            self.assertIn("SNMP4J",poll.grid.model.rows[0]["Value"])
            self.assertIsNone(poll.grid.model.rows[0]["_number"])
            poll.close()
        finally:
            peer.close()

    def test_compare_walks_and_two_live_connections(self):
        peer=Peer()
        peer2=Peer()
        try:
            peer.sample(100,1000,0)
            peer2.sample(125,1000,0)
            s=self.w.session()
            s.form.port.setValue(peer.port)
            for op in ("WALK","BULK WALK"):
                if op=="BULK WALK":
                    comp=self.w.open_comparison()
                    peer.sample(150,1100,0)
                s.oid.setText("1.3.6.1.2.1.2.2.1.10")
                s.op.setCurrentText(op)
                s.go.click()
                wait(lambda:s.task is None)
            self.assertEqual(len(self.w.captures),2)
            self.assertIsNot(comp.left.currentData(),comp.right.currentData())
            comp.go.click()
            wait(lambda:comp.task is None)
            self.assertEqual(len(comp.rows),4)
            self.assertEqual(len(comp.grid.model.rows),1)
            delta=comp.grid.model.rows[0]
            self.assertEqual((delta["Left value"],delta["Right value"]),("100","150"))
            comp.only.setChecked(False)
            self.assertEqual(len(comp.grid.model.rows),4)
            self.w.change_language("ru")
            self.assertIn("Изменено 1",comp.status.text())
            self.assertEqual(comp.grid.model.value(delta,"Status"),"Изменено")
            file=Path(self.tmp.name)/"walk.fwsnap"
            with patch("fieldwork.comparison.QFileDialog.getSaveFileName",return_value=(str(file),"")):
                comp.save_file(comp.right)
                wait(lambda:comp.task is None)
            self.assertTrue(file.exists())
            with patch("fieldwork.comparison.QFileDialog.getOpenFileName",return_value=(str(file),"")):
                comp.open_file()
                wait(lambda:comp.task is None)
            comp.go.click()
            wait(lambda:comp.task is None)
            self.assertEqual(sum(r["_kind"]=="changed" for r in comp.rows),1)
            s2=self.w.new_session()
            s2.form.port.setValue(peer2.port)
            comp.prepare()
            comp.mode.setCurrentIndex(1)
            comp.first_device.setCurrentIndex(0)
            comp.second_device.setCurrentIndex(1)
            comp.oid.setText("1.3.6.1.2.1.2.2.1.10.1, 1.3.6.1.2.1.1.5.0")
            comp.go.click()
            wait(lambda:comp.task is None)
            self.assertEqual(len(comp.rows),2)
            delta=next(r for r in comp.rows if r["_kind"]=="changed")
            self.assertEqual((delta["Left value"],delta["Right value"]),("150","125"))
            self.assertEqual(self.w.captures[-1].device,f"127.0.0.1:{peer2.port}")
            self.assertEqual(self.w.captures[-2].device,f"127.0.0.1:{peer.port}")
            self.w.close_session(1)
            self.assertIsNone(comp.second_device.currentData())
        finally:
            peer2.close()
            peer.close()

    def test_cancel_poll_and_comparison_and_recover_after_error(self):
        s=self.w.session()
        s.form.port.setValue(self.peer.port)
        poll=s.open_poll("1.3.6.1.2.1.99.99.0")
        poll.start.click()
        wait(lambda:bool(poll.grid.model.rows))
        self.assertIsNone(poll.grid.model.rows[0]["_number"])
        self.assertIn("NoSuchInstance",str(poll.grid.model.rows[0]["Status"]))
        poll.stop.click()
        poll.oid.setText("1.3.6.1.2.1.1.1.0")
        poll.start.click()
        wait(lambda:bool(poll.grid.model.rows))
        self.assertIn("SNMP4J",poll.grid.model.rows[0]["Value"])
        poll.close()
        other=self.w.new_session()
        other.form.port.setValue(9)
        comp=self.w.open_comparison()
        comp.mode.setCurrentIndex(1)
        comp.first_device.setCurrentIndex(0)
        comp.second_device.setCurrentIndex(1)
        comp.oid.setText("1.3.6.1.2.1.1.1.0")
        comp.go.click()
        self.assertIsNotNone(comp.task)
        comp.stop.click()
        QTest.qWait(250)
        self.assertFalse(comp.rows)
        self.assertEqual(self.w.captures,[])
        other.form.port.setValue(self.peer.port)
        comp.go.click()
        wait(lambda:comp.task is None)
        self.assertEqual([r["_kind"] for r in comp.rows],["equal"])
        self.w.close_session(1)

    def test_resources_and_defaults(self):
        self.assertEqual(set(i18n.CATALOGS["en"]),set(i18n.CATALOGS["ru"]))
        for key,text in i18n.CATALOGS["en"].items():
            fields=lambda s:{v for _,v,_,_ in string.Formatter().parse(s) if v}
            self.assertEqual(fields(text),fields(i18n.CATALOGS["ru"][key]),key)
        if sys.platform == "win32":
            with patch("ctypes.windll.kernel32.GetUserDefaultUILanguage",return_value=0x0419):
                self.assertEqual(i18n.system_language(),"ru")
            with patch("ctypes.windll.kernel32.GetUserDefaultUILanguage",return_value=0x0411):
                self.assertEqual(i18n.system_language(),"en")
        with tempfile.TemporaryDirectory() as directory:
            store=StateStore(directory)
            with patch("fieldwork.window.system_language",return_value="ru"):
                first=Window(store,{})
                first.close()
            self.assertEqual(store.load()["language"],"ru")
            with patch("fieldwork.window.system_language",return_value="en"):
                restored=Window(store,store.load())
                try:
                    self.assertEqual(restored.session().go.text(),"Выполнить")
                finally:
                    restored.close()
        self.w.change_language("ru")
        self.w.session().form.version.setCurrentText("v3")
        self.w.session().form.level.setCurrentText("authPriv")
        self.w.session().form.username.setText("reader")
        self.w.session().form.auth.setCurrentIndex(self.w.session().form.auth.findData("MD5 (legacy)"))
        self.assertIn("устар.",self.w.session().form.auth.currentText())
        self.assertEqual(self.w.session().form.device().auth,"MD5 (legacy)")
        with self.assertRaisesRegex(ValueError,"пароль"):
            self.w.session().form.device().validate()

    def test_virtual_grid_receives_20000_live_values(self):
        s=self.w.session()
        s.form.port.setValue(self.peer.port)
        s.rep.setValue(128)
        s.op.setCurrentText("BULK WALK")
        s.oid.setText("1.3.6.1.4.1.8072.9999.1")
        s.go.click()
        wait(lambda:s.run_count>0)
        s.filter.setText("Counter64")
        wait(lambda:s.task is None,90)
        self.assertEqual(s.results.proxy.rowCount(),20000)
        s.results.view.scrollToBottom()
        last=s.results.model.rows[-1]
        self.assertEqual(last["_bind"].number,20000*10000000001)
        self.assertEqual(s.run_count,20000)

    def test_receiver_sender_controls_and_template(self):
        from dataclasses import asdict
        from unittest.mock import patch
        import socket
        w=self.w
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as probe:
            probe.bind(("127.0.0.1",0))
            port=probe.getsockname()[1]
        r=w.receiver
        r.address.setCurrentText("127.0.0.1")
        r.port.setValue(port)
        r.start.click()
        wait(lambda:r.stop.isEnabled())
        w.navigate(3)
        sender=w.sender
        sender.form.port.setValue(port)
        sender.kind.setCurrentText("Inform")
        sender.times.setValue(2)
        sender.delay.setValue(.1)
        sender.editor.add("1.3.6.1.2.1.1.5.0","OCTET STRING","network test")
        with patch("fieldwork.notifications.QInputDialog.getText",return_value=("rack alert",True)):
            sender.save_template()
        sender.oid.clear()
        sender.load_template(sender.templates.findText("rack alert"))
        self.assertTrue(sender.oid.text())
        sender.go.click()
        wait(lambda:sender.task is None and r.grid.model.rowCount()==2)
        self.assertEqual(r.totals,[2,0,2])
        self.assertEqual([str(x["Status"]) for x in sender.output.model.rows],["Acknowledged","Acknowledged"])
        r.filters[-1].setText("unmatched-test")
        self.assertEqual(r.grid.model.rowCount(),0)
        r.filters[-1].setText("network test")
        self.assertEqual(r.grid.model.rowCount(),2)
        r.stop.click()
        self.assertTrue(r.start.isEnabled())

    def test_receiver_v3_users_without_engine_ids(self):
        import socket
        receiver=self.w.receiver
        self.w.change_language("ru")
        self.w.navigate(2)
        self.assertEqual(receiver.usm.text(),"Пользователи SNMPv3")
        dialog=ReceiverUsersDialog(receiver)
        try:
            for name,auth,level,password in (("auth3","SHA-256",1,"auth-test-only"),
                    ("priv1","SHA-256",2,"auth-test-only"),("auth2","SHA-224",1,"wrong-password")):
                dialog.user.setText(name)
                dialog.level.setCurrentIndex(level)
                dialog.auth.setCurrentIndex(dialog.auth.findData(auth))
                dialog.auth_password.setText(password)
                dialog.priv_password.setText("priv-test-only" if level==2 else "")
                self.assertEqual(dialog.remote.text(),"")
                dialog.save_user.click()
            self.assertEqual([p["peer"] for p in self.store.load()["receiver"]["users"]],["","",""])
        finally:
            dialog.close()
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as probe:
            probe.bind(("127.0.0.1",0))
            port=probe.getsockname()[1]
            receiver.address.setCurrentText("127.0.0.1")
            receiver.port.setValue(port)
            receiver.start.click()
            wait(lambda:receiver.start.isEnabled())
            self.assertIn("Не удалось запустить приём",receiver.status.text())
        receiver.start.click()
        wait(lambda:receiver.stop.isEnabled())
        self.assertIn(f"Приём включён · 127.0.0.1:{port}",receiver.status.text())
        self.assertEqual(receiver.community.echoMode(),QLineEdit.EchoMode.Password)
        self.assertTrue(receiver.community_visibility.isEnabled())
        receiver.community_visibility.click()
        self.assertEqual(receiver.community.displayText(),"public")
        receiver.community_visibility.click()
        self.assertEqual(receiver.community.echoMode(),QLineEdit.EchoMode.Password)
        for count,(kind,user,level) in enumerate((("Trap","auth3","authNoPriv"),
                ("Trap","priv1","authPriv"),("Inform","priv1","authPriv")),1):
            self.peer.send("v3",kind,port,user)
            wait(lambda:len(receiver.records)==count)
            self.assertEqual((receiver.records[-1]["kind"],receiver.records[-1]["level"]),(kind,level))
            self.assertEqual(self.peer.wait("SENT"),"SENT ACK" if kind=="Inform" else "SENT TRAP")
        self.peer.send("v3","Trap",port,"auth2")
        self.assertEqual(self.peer.wait("SENT"),"SENT TRAP")
        wait(lambda:receiver.totals[1]>0)
        self.assertEqual(receiver.totals,[3,1,1])
        self.assertIn(receiver.records[-1]["timestamp"],receiver.last_received.text())
        self.assertNotIn(("auth2",IDENTITY),receiver.receiver.dynamic_users)
        other_engine="80001370050A0B0C0D0E"
        other=Peer(identity=other_engine)
        try:
            other.send("v3","Trap",port,"priv1")
            wait(lambda:len(receiver.records)==4)
            self.assertEqual(receiver.records[-1]["engine_id"],other_engine)
            self.assertEqual(other.wait("SENT"),"SENT TRAP")
        finally:
            other.close()
        receiver.stop.click()
        self.assertEqual(receiver.status.text(),"Приём остановлен")

    def test_receiver_users_button_aligned_with_receiver_heading(self):
        w=self.w
        receiver=w.receiver
        w.navigate(2)
        for language in ("en","ru"):
            w.change_language(language)
            for scale,font in (("100%",16),("200%",16),("200%",24)):
                with self.subTest(language=language,scale=scale,font=font):
                    w.state["scale"]=scale
                    w.state["font_size"]=font
                    w.apply_theme()
                    w.resize(1280,800)
                    application().processEvents()
                    button=receiver.usm
                    self.assertIs(button.parentWidget(),receiver.heading.parentWidget())
                    self.assertLessEqual(abs(button.geometry().center().y()-receiver.heading.geometry().center().y()),1)
                    self.assertGreater(button.geometry().left(),receiver.heading.geometry().right())
                    self.assertEqual(button.visibleRegion().boundingRect(),button.rect())

    def test_onboarding_defaults_to_mibs_on_demand(self):
        store=StateStore(Path(self.tmp.name)/"new-workspace")
        with patch.object(FirstRunDialog,"exec",lambda dialog:dialog.reject()):
            state=load_startup_state(store)
        self.assertFalse(state["standard_mibs"])
        with patch.object(FirstRunDialog,"exec",side_effect=AssertionError("Repeated first-run dialog")):
            self.assertFalse(load_startup_state(store)["standard_mibs"])
        def choose_all(dialog):
            dialog.theme.setCurrentIndex(1)
            dialog.size.setValue(20)
            dialog.scale.setCurrentText("150%")
            dialog.mib_mode.setCurrentIndex(1)
            dialog.accept()
        configured=StateStore(Path(self.tmp.name)/"configured-workspace")
        with patch.object(FirstRunDialog,"exec",choose_all):
            state_with_choices=load_startup_state(configured)
        self.assertEqual(state_with_choices,{"theme":"Dark","font_size":20,"scale":"150%","standard_mibs":True})
        fresh=Window(store,state)
        try:
            self.assertFalse(fresh.catalog.modules)
            self.assertEqual(fresh.catalog.resolve("1.3.6.1.2.1.1.1.0")[-2:],(1,0))
            fresh.settings.change_mib_mode(1)
            wait(lambda:fresh.mib_job is None,25)
            self.assertTrue(fresh.standard_mibs)
            self.assertIn("IF-MIB",fresh.catalog.modules)
            fresh.settings.change_mib_mode(0)
            wait(lambda:fresh.mib_job is None,25)
            self.assertFalse(fresh.catalog.modules)
        finally:
            fresh.close()

    def test_snmpv3_security_disclosure_validates_and_masks_passwords(self):
        form=self.w.session().form
        form.version.setCurrentText("v3")
        self.assertTrue(form.security_toggle.isChecked())
        form.set_device(Device(version="v3",username="test-user",level="authPriv",
                               auth_password="known-auth",priv_password="known-priv"))
        self.assertFalse(form.security_toggle.isChecked())
        self.assertIn("test-user",form.security_summary.text())
        self.assertNotIn("known-auth",form.security_summary.text())
        form.security_toggle.click()
        form.auth_reveal.click()
        self.assertEqual(form.auth_password.displayText(),"known-auth")
        self.assertEqual(form.priv_password.echoMode(),QLineEdit.EchoMode.Password)
        form.security_toggle.click()
        self.assertEqual(form.auth_password.echoMode(),QLineEdit.EchoMode.Password)
        form.priv_password.clear()
        with self.assertRaises(ValueError):
            form.validated_device()
        self.assertTrue(form.security_toggle.isChecked())
        self.assertTrue(form.priv_password.hasFocus())

    def test_large_scale_layout_and_column_width_round_trip(self):
        w=self.w
        w.change_language("ru")
        w.resize(1100,720)
        grid=w.session().results
        form=w.session().form
        form.set_device(Device(version="v3",username="test-user",level="authPriv",
                               auth_password="known-auth",priv_password="known-priv"))
        form.expand_security(True)
        column=RESULT_COLS.index("Response Time")
        hidden_column=RESULT_COLS.index("Reason")
        grid.view.setColumnWidth(column,155)
        grid.view.setColumnWidth(hidden_column,247)
        w.state["scale"]="200%"
        w.apply_theme()
        application().processEvents()
        self.assertTrue(w.nav_compact.isVisible())
        for page in (0,5):
            w.navigate(page)
            application().processEvents()
            scroll=w.stack.currentWidget()
            self.assertEqual(scroll.horizontalScrollBar().maximum(),0)
        check=w.settings.raw
        option=QStyleOptionButton()
        option.initFrom(check)
        self.assertGreater(check.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator,option,check).width(),20)
        self.assertGreater(grid.view.columnWidth(column),155)
        grid.view.setColumnHidden(hidden_column,True)
        saved=grid.save_header()
        w.state["scale"]="100%"
        w.apply_theme()
        self.assertEqual(grid.view.columnWidth(column),155)
        restored=Grid(RESULT_COLS)
        restored.restore_header(saved)
        self.assertEqual(restored.view.columnWidth(column),155)
        self.assertTrue(restored.view.isColumnHidden(hidden_column))
        restored.view.setColumnHidden(hidden_column,False)
        self.assertEqual(restored.view.columnWidth(hidden_column),247)
        self.assertEqual(grid.visible_columns()[:3],[RESULT_COLS.index(name) for name in ("Name","OID","Value")])

    def test_receiver_user_unsaved_changes(self):
        receiver=self.w.receiver
        dialog=ReceiverUsersDialog(receiver)
        dialog.show()
        def choose(text):
            def click():
                box=QApplication.activeModalWidget()
                next(button for button in box.buttons() if button.text()==i18n.t(text)).click()
            QTimer.singleShot(0,click)
        dialog.user.setText("reader")
        choose("action.cancel")
        dialog.close_button.click()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.user.text(),"reader")
        self.assertFalse(receiver.users)
        choose("action.discard_user")
        QTest.keyClick(dialog,Qt.Key.Key_Escape)
        self.assertFalse(dialog.isVisible())
        self.assertFalse(receiver.users)

        dialog=ReceiverUsersDialog(receiver)
        dialog.show()
        dialog.user.setText("reader")
        dialog.level.setCurrentIndex(1)
        choose("action.save")
        with patch("fieldwork.notifications.warn") as warning:
            dialog.close()
            warning.assert_called_once()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.user.text(),"reader")
        dialog.auth_password.setText("auth-test-only")
        choose("action.save")
        dialog.close()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.store.load()["receiver"]["users"][0]["device"]["username"],"reader")

        dialog=ReceiverUsersDialog(receiver)
        dialog.show()
        dialog.grid.view.setCurrentIndex(dialog.grid.proxy.index(0,0))
        dialog.edit_selected()
        dialog.user.setText("renamed")
        dialog.save_user.click()
        dialog.close()
        self.assertFalse(dialog.isVisible())
        self.assertEqual([p["device"]["username"] for p in receiver.users],["renamed"])

