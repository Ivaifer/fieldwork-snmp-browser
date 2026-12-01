"""Exercise the actual MIB Manager selection, batch controls and background loading."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from fieldwork import i18n
from fieldwork.storage import StateStore
from fieldwork.window import Window
from tests.test_core import PARENT, CHILD
from tests.test_ui import application, wait


class MibUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        application()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name).resolve()
        self.store=StateStore(self.root/"workspace")
        self.w=Window(self.store,{"language":"en"})
        self.w.resize(1650,1050)
        self.w.show()
        self.w.manage_mibs()
        self.manager=self.w.manager
        application().processEvents()

    def tearDown(self):
        if self.w.mib_job:
            self.w.mib_cancel.set()
            wait(lambda:self.w.mib_job is None,20)
        self.w.close()
        application().processEvents()
        self.w.deleteLater()
        self.tmp.cleanup()
        i18n.set_language("en")

    def import_fixture(self):
        self.parent=self.root/"root.weird"
        self.child=self.root/"child.mib"
        self.other=self.root/"other.my"
        self.parent.write_text(PARENT,encoding="utf-8")
        self.child.write_text(CHILD,encoding="utf-8")
        self.other.write_text(CHILD.replace("FWS-CHILD","FWS-OTHER").replace("testThing","otherThing").replace("testFlags","otherFlags"),encoding="utf-8")
        self.w.load_mibs([str(self.parent),str(self.child),str(self.other)])
        wait(lambda:self.w.mib_job is None,20)
        self.assertIn("FWS-CHILD",self.w.catalog.modules)
        self.assertIn("FWS-OTHER",self.w.catalog.modules)
        self.manager.search.setText("FWS-")
        application().processEvents()

    def select_name(self,name,modifier=Qt.KeyboardModifier.NoModifier):
        view=self.manager.grid.view
        proxy=self.manager.grid.proxy
        index=next(proxy.index(i,0) for i in range(proxy.rowCount()) if proxy.index(i,0).data()==name)
        view.scrollTo(index)
        application().processEvents()
        QTest.mouseClick(view.viewport(),Qt.MouseButton.LeftButton,modifier,view.visualRect(index).center())

    def test_ctrl_shift_select_all_and_batch_unload_dependencies(self):
        self.manager.search.setText("SNMP-USER-BASED")
        self.assertEqual(self.manager.grid.proxy.rowCount(),1)
        self.import_fixture()
        m=self.manager
        self.select_name("FWS-CHILD")
        self.select_name("FWS-OTHER",Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(m.selected(),{"FWS-CHILD","FWS-OTHER"})
        self.assertIn("2 selected",m.selected_count.text())
        m.unload.click()
        self.assertNotIn("FWS-CHILD",self.w.catalog.modules)
        self.assertNotIn("FWS-OTHER",self.w.catalog.modules)
        self.assertIn("FWS-ROOT",self.w.catalog.modules)
        self.select_name("FWS-CHILD")
        self.select_name("FWS-ROOT",Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(len(m.selected()),3)
        m.load.click()
        wait(lambda:self.w.mib_job is None,20)
        self.select_name("FWS-ROOT")
        with patch.object(m,"confirm",return_value=False) as confirm:
            m.unload.click()
            confirm.assert_called_once()
        self.assertIn("FWS-CHILD",self.w.catalog.modules)
        with patch.object(m,"confirm",return_value=True) as confirm:
            m.unload.click()
            self.assertEqual(confirm.call_args.args[2],{"FWS-CHILD","FWS-OTHER"})
        self.assertFalse(set(self.w.catalog.modules)&{"FWS-ROOT","FWS-CHILD","FWS-OTHER"})
        self.assertTrue(self.parent.exists() and self.child.exists() and self.other.exists())
        self.w.save()
        state=self.store.load()
        self.assertEqual(set(state["mib_library"]["excluded"]),{"FWS-ROOT","FWS-CHILD","FWS-OTHER"})

    def test_batch_remove_all_users_preserves_originals_and_restart(self):
        self.import_fixture()
        m=self.manager
        m.grid.view.setFocus()
        QTest.keyClick(m.grid.view,Qt.Key.Key_A,Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(m.selected()),3)
        with patch.object(m,"confirm",return_value=True) as confirm:
            m.remove.click()
            wait(lambda:self.w.mib_job is None,20)
            confirm.assert_called_once()
        self.assertFalse(set(self.w.library.selected)&{"FWS-ROOT","FWS-CHILD","FWS-OTHER"})
        self.assertFalse(self.w.library.state["files"])
        self.assertTrue(self.parent.exists() and self.child.exists() and self.other.exists())
        self.assertIn("Processed 3",m.progress.text())
        state=self.store.load()
        other=Window(self.store,state)
        try:
            application().processEvents()
            wait(lambda:other.mib_job is None,20)
            self.assertNotIn("FWS-CHILD",other.catalog.modules)
            self.assertIn("SNMP-USER-BASED-SM-MIB",other.catalog.modules)
        finally:
            other.close()

    def test_retry_missing_dependency_details_and_live_language(self):
        child=self.root/"child.asn"
        child.write_text(CHILD,encoding="utf-8")
        self.w.load_mibs([str(child)])
        wait(lambda:self.w.mib_job is None,20)
        m=self.manager
        m.search.setText("FWS-CHILD")
        self.select_name("FWS-CHILD")
        self.assertIn("Unresolved",m.grid.current()["State"])
        self.assertIn("FWS-ROOT",m.detail.toPlainText())
        self.assertIn("testRoot",m.detail.toPlainText())
        self.assertIn(str(child),m.detail.toPlainText())
        self.w.change_language("ru")
        self.assertIn("Не разрешены",m.grid.current()["State"])
        self.assertIn("FWS-ROOT",m.detail.toPlainText())
        (self.root/"dependency").write_text(PARENT,encoding="utf-8")
        m.build_actions()
        m.action_menu.actions()[-1].trigger()
        wait(lambda:self.w.mib_job is None,20)
        self.assertEqual(self.w.catalog.resolve("testThing.0")[-2:],(7,0))
        self.w.change_language("en")
        self.select_name("FWS-CHILD")
        self.assertEqual(m.grid.current()["State"],"Loaded manually")

    def test_file_picker_loads_dependencies_without_opening_disk_image(self):
        child=self.root/"child.custom"
        child.write_text(CHILD,encoding="utf-8")
        (self.root/"FWS-ROOT").write_text(PARENT,encoding="utf-8")
        unrelated=self.root/"disk.qcow2"
        unrelated.write_bytes(b"QFI\xfb")
        unneeded=self.root/"unneeded.mib"
        unneeded.write_text(PARENT.replace("FWS-ROOT","UNNEEDED-MIB"),encoding="utf-8")
        open_file=Path.open
        opened=[]
        def track_open(path,*args,**kwargs):
            opened.append(path)
            return open_file(path,*args,**kwargs)
        with patch.object(Path,"open",track_open), patch(
                "fieldwork.mib_manager.QFileDialog.getOpenFileNames",return_value=([str(child)],"")):
            self.manager.import_files.click()
            wait(lambda:self.w.mib_job is None,20)
        self.assertIn("FWS-CHILD",self.w.catalog.modules)
        self.assertIn("FWS-ROOT",self.w.catalog.modules)
        self.assertNotIn(unrelated,opened)
        self.assertNotIn(unneeded,opened)

    def test_footer_stays_visible_at_high_scale_in_short_dialog(self):
        self.w.change_language("ru")
        self.w.state.update(scale="200%",font_size=24)
        self.w.apply_theme()
        self.manager.resize(800,350)
        application().processEvents()
        for button in (self.manager.load,self.manager.unload,self.manager.remove,self.manager.actions,
                       next(button for button in self.manager.findChildren(QPushButton)
                            if button.text()==i18n.t("action.close"))):
            self.assertEqual(button.visibleRegion().boundingRect(),button.rect(),button.text())

    def test_cancel_background_index_keeps_active_catalog(self):
        folder=self.root/"many"
        folder.mkdir()
        for i in range(200):
            (folder/f"{i}.mib").write_text(PARENT.replace("FWS-ROOT",f"QA-ROOT-{i}").replace("testRoot",f"testRoot{i}"),encoding="utf-8")
        before=self.w.catalog
        self.w.load_mibs([str(folder)])
        self.manager.stop.click()
        wait(lambda:self.w.mib_job is None,20)
        self.assertIs(self.w.catalog,before)
        self.assertFalse(self.w.library.state["files"])
        self.assertTrue(self.manager.import_files.isEnabled())
        self.assertFalse(self.manager.stop.isEnabled())

    def test_all_actions_and_builtin_library_restoration(self):
        self.import_fixture()
        m=self.manager
        m.build_actions()
        m.action_menu.actions()[0].trigger()
        self.assertEqual(len(m.selected()),3)
        m.action_menu.actions()[3].trigger()
        self.assertFalse(set(self.w.catalog.modules)&{"FWS-ROOT","FWS-CHILD","FWS-OTHER"})
        self.assertEqual(len(self.w.library.state["files"]),3)
        with patch.object(m,"confirm",return_value=True) as confirm:
            m.action_menu.actions()[2].trigger()
            wait(lambda:self.w.mib_job is None,20)
            confirm.assert_called_once()
        self.assertFalse(self.w.library.selected)
        self.assertFalse(self.w.library.state["files"])
        self.assertTrue(self.parent.exists() and self.child.exists() and self.other.exists())
        m.base.setChecked(False)
        wait(lambda:self.w.mib_job is None,20)
        m.base.setChecked(True)
        wait(lambda:self.w.mib_job is None,20)
        self.assertEqual(len(self.w.catalog.modules),115)
        self.assertIn("SNMP-USER-BASED-SM-MIB",self.w.catalog.modules)
        self.assertNotIn("FWS-CHILD",self.w.catalog.modules)
        m.build_actions()
        m.action_menu.actions()[1].trigger()
        self.assertFalse(self.w.catalog.modules)
        self.assertEqual(self.w.catalog.resolve("1.3.6.1.2.1"),(1,3,6,1,2,1))
