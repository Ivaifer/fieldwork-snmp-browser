from .i18n import t, bind, render, header
import asyncio
from collections import deque
from dataclasses import asdict
from pathlib import Path
import secrets
import threading
from copy import deepcopy

from PySide6.QtCore import Qt,QByteArray,QSignalBlocker,QTimer
from PySide6.QtGui import QKeySequence,QShortcut
from PySide6.QtWidgets import (
    QApplication, QLabel, QMainWindow, QStackedWidget, QTabBar, QVBoxLayout, QWidget
)
from .browser import Session,state_of
from .comparison import ComparisonDialog
from .management import HistoryPage,MibManager,SettingsPage
from .mibs import Catalog
from .mib_library import ModuleLibrary
from .notifications import ReceiverPage,SenderPage
from .runtime import Bridge
from .setup import HelpDialog
from .style import apply_style,mark
from . import i18n
from . import __version__
from .i18n import set_language,system_language,refresh_widget
from .widgets import BindEditor, Grid, scrolled
from .widgets import btn,column,combo,guarded,label,row,tr,warn,wrapping_row


ENGINE_STATUS={"Discovered":"status.engine","Engine ID changed":"status.engine_changed","Engine boots changed":"status.boots_changed","Duplicate engine ID":"status.duplicate"}


class EngineBook:
    def __init__(self):
        self.entries={}
        self.dirty=False

    def observe(self,f):
        if f.get("version")!="v3" or f["direction"]!="RX" or not f.get("engine_id") or f.get("issue"):
            return
        peer=tuple(f["source"])
        eid=f["engine_id"]
        old=self.entries.get(peer)
        status="Discovered"
        if old:
            status=old["Status"]
            if old["Engine ID"]!=eid:
                status="Engine ID changed"
            elif old["Boots"]!=f["boots"]:
                status="Engine boots changed"
        self.entries[peer]={"Device":f"{peer[0]}:{peer[1]}","Engine ID":eid,"Boots":f["boots"],
            "Engine time":f["engine_time"],"Last seen":f["timestamp"],"Status":status}
        while len(self.entries)>1024:
            del self.entries[next(iter(self.entries))]
        self.dirty=True

    def rows(self):
        counts={}
        for r in self.entries.values():
            counts[r["Engine ID"]]=counts.get(r["Engine ID"],0)+1
        return [{**r,"Status":"Duplicate engine ID" if counts[r["Engine ID"]]>1 else r["Status"]} for r in self.entries.values()]

    def clear(self):
        self.entries.clear()
        self.dirty=True


class Window(QMainWindow):
    def __init__(self,store,state):
        super().__init__()
        self.store,self.state=store,state
        set_language(state.get("language") or system_language())
        self.state["language"]=i18n.language
        bind(self,"setWindowTitle",t("app.title",version=__version__))
        self.setWindowIcon(mark())
        self.setAcceptDrops(True)
        self.bridge=Bridge()
        self.capture=False
        self.excluded=set(state.get("excluded",[]))
        self.standard_mibs=state.get("standard_mibs",True)
        self.catalog=Catalog.standard(self.excluded,self.standard_mibs)
        self.sources=state.get("sources",{})
        library_state=state.get("mib_library")
        if library_state is None:
            library_state={"validation":"compatibility" if state.get("sources") else "strict"}
        self.library=ModuleLibrary(self.store.root/"mibs",library_state,self.catalog.doc)
        self.library.doc={**self.catalog.doc,"modules":{n:self.catalog.doc["modules"][n] for n in self.catalog.modules},
                          "providers":self.library.state["providers"]}
        self.catalog=Catalog(self.library.doc)
        if "mib_library" not in state:
            self.library.state["files"]={cached:original for original,cached in self.sources.items()}
            self.library.state["excluded"]=sorted(self.excluded)
        self.mib_cancel=threading.Event()
        self.mib_progress=t("status.ready")
        self.mib_deleting=False
        self.close_after_mibs=False
        self.profiles=state.get("profiles",[])
        self.history=state.get("history",[])
        self.recent=state.get("recent",[])
        self.templates=state.get("templates",{})
        self.sessions=[]
        self.bookmarks=state.setdefault("bookmarks",{})
        self.captures=[]
        self.comparison=None
        self.pending=deque(maxlen=1500)
        self.trace_lock=threading.Lock()
        self.engine_book=EngineBook()
        self.mib_job=None
        self.manager=None
        self.closing=False
        self.nav=QTabBar()
        self.nav.setObjectName("nav")
        self.nav.setExpanding(False)
        self.nav.setDrawBase(False)
        self.nav_keys=("nav.browser","nav.table","nav.receiver","nav.sender","nav.history","nav.settings")
        for title in self.nav_keys:
            self.nav.addTab(tr(title))
        self.nav_compact=combo(self.nav_keys)
        bind(self.nav_compact,"setAccessibleName",t("label.main_navigation"))
        self.nav_compact.activated.connect(self.navigate)
        brand=QLabel()
        brand.setPixmap(self.windowIcon().pixmap(39,39))
        self.indicator=label('status.listener_off',"hint")
        self.indicator.setWordWrap(True)
        self.indicator.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
        header=wrapping_row(brand,label('app.brand',"brand"),label('app.product',"wordmark"),
                            (self.indicator,1),btn("action.help",self.show_help))
        self.stack=QStackedWidget()
        self.session_stack=QStackedWidget()
        self.session_bar=QTabBar()
        self.session_bar.setExpanding(False)
        self.session_bar.setDrawBase(False)
        self.session_bar.setTabsClosable(True)
        self.session_bar.tabCloseRequested.connect(self.close_session)
        self.session_bar.currentChanged.connect(self.activate_session)
        self.profile_stack=QStackedWidget()
        toolbar=wrapping_row((self.session_bar,2),btn('nav.new',self.new_session),(self.profile_stack,1),
                    btn('action.save_profile',lambda:self.settings.save_current()))
        self.session_host=column(toolbar,(self.session_stack,1))
        self.stack.addWidget(scrolled(self.session_host))
        self.receiver=ReceiverPage(self,state.get("receiver",{}))
        self.sender=SenderPage(self,state.get("sender",{}))
        self.diag=HistoryPage(self)
        self.settings=SettingsPage(self)
        self.fixed_grids={"receiver":self.receiver.grid,"deliveries":self.sender.output,
                          "requests":self.diag.requests,"packets":self.diag.packets,
                          "engines":self.diag.engines,"profiles":self.settings.profile_grid}
        for name,grid in self.fixed_grids.items():
            if saved:=state.get("grid_headers",{}).get(name):
                grid.restore_header(saved)
        for page in (self.receiver,self.sender,self.diag,self.settings):
            self.stack.addWidget(scrolled(page))
        center=QWidget()
        lay=QVBoxLayout(center)
        lay.setContentsMargins(16,10,16,8)
        lay.setSpacing(8)
        lay.addWidget(header)
        lay.addWidget(self.nav)
        lay.addWidget(self.nav_compact)
        lay.addWidget(self.stack,1)
        self.setCentralWidget(center)
        for data in state.get("sessions",[]) or [{}]:
            self.new_session(data)
        self.session_bar.setCurrentIndex(min(int(state.get("active",0)),len(self.sessions)-1))
        self.nav.currentChanged.connect(self.navigate)
        self.navigate(min(5,max(0,state.get("page",0))))
        self.resize(1560,980)
        screen=QApplication.primaryScreen()
        if screen:
            size=screen.availableGeometry().size()
            self.resize(min(self.width(),size.width()-30),min(self.height(),size.height()-45))
        if state.get("geometry"):
            self.restoreGeometry(QByteArray.fromBase64(state["geometry"].encode()))
        self.apply_theme()
        self.trace_timer=QTimer(self,interval=140)
        self.trace_timer.timeout.connect(self.flush)
        self.trace_timer.start()
        self.save_timer=QTimer(self,singleShot=True,interval=450)
        self.save_timer.timeout.connect(lambda:self.save(quiet=True))
        for key,fn in (("F5",self.execute_current),("Ctrl+Return",self.execute_current),("Escape",self.stop_current),
                       ("F1",self.show_help),("F8",lambda:self.session().open_poll(self.session().oid.text())),("Ctrl+D",lambda:self.session().bookmark()),("Ctrl+L",self.manage_mibs),("Ctrl+F",self.find_current),("Ctrl+T",self.new_session)):
            QShortcut(QKeySequence(key),self,activated=guarded(self,fn))
        if self.sources or state.get("mib_library"):
            QTimer.singleShot(0,lambda:self.load_mibs([]))

    def identity(self,role):
        key=role+"_engine_id"
        if key not in self.state:
            # RFC 3411 enterprise-specific octet format under the PySNMP enterprise number.
            self.state[key]="80004FB805"+secrets.token_hex(12).upper()
        return self.state[key]

    def reserve_engine(self,role):
        identity=self.identity(role)
        key=role+"_boots"
        self.state[key]=int(self.state.get(key,0))+1
        if self.state[key]>=2147483647:
            raise ValueError(t('error.engine_boots'))
        self.save(required=True)
        return identity,self.state[key]

    def new_session(self,data=None):
        s=Session(self,data)
        self.sessions.append(s)
        self.session_stack.addWidget(s)
        self.profile_stack.addWidget(s.profiles)
        index=self.session_bar.addTab((data or {}).get("title") or s.form.host.text() or tr('nav.connection'))
        self.session_bar.setCurrentIndex(index)
        self.activate_session(index)
        if hasattr(self,"settings") and self.nav.currentIndex()>1:
            self.navigate(0)
        if self.comparison and self.comparison.isVisible():
            self.comparison.refresh_devices()
        return s

    def add_capture(self,snapshot):
        self.captures.append(snapshot)
        while len(self.captures)>8 or sum(len(s.values) for s in self.captures)>200_000:
            self.captures.pop(0)
        if self.comparison:
            self.comparison.refresh_sources()

    def open_comparison(self):
        if self.comparison is None:
            self.comparison=ComparisonDialog(self)
        self.comparison.prepare()
        return self.comparison

    def session(self):
        return self.sessions[max(0,self.session_bar.currentIndex())]

    def rename_session(self,s,name):
        if s in self.sessions:
            self.session_bar.setTabText(self.sessions.index(s),name)

    def activate_session(self,index):
        if 0<=index<len(self.sessions):
            self.session_stack.setCurrentIndex(index)
            self.profile_stack.setCurrentIndex(index)
            self.sessions[index].switch_view(self.nav.currentIndex()==1)

    def reset_client(self,s):
        if s.client:
            self.bridge.loop.call_soon_threadsafe(s.client.close)
            s.client=None

    def close_session(self,index):
        if len(self.sessions)==1:
            self.statusBar().showMessage(tr('status.keep_tab'),2500)
            return
        s=self.sessions[index]
        s.retired=True
        if s.tracker:
            s.tracker.close()
            s.tracker.deleteLater()
        s.stop()
        self.reset_client(s)
        self.sessions.pop(index)
        self.profile_stack.removeWidget(s.profiles)
        self.session_stack.removeWidget(s)
        self.session_bar.removeTab(index)
        self.activate_session(self.session_bar.currentIndex())
        s.deleteLater()
        s.profiles.deleteLater()
        if self.comparison:
            self.comparison.refresh_devices()

    def navigate(self,index):
        if self.nav.currentIndex()!=index:
            self.nav.setCurrentIndex(index)
            return
        self.stack.setCurrentIndex(max(0,index-1))
        self.nav_compact.setCurrentIndex(index)
        if index<2 and self.sessions:
            self.session().switch_view(index==1)

    def execute_current(self):
        if self.nav.currentIndex()<2:
            self.session().execute()
        elif self.nav.currentIndex()==3:
            self.sender.send()

    def stop_current(self):
        index=self.nav.currentIndex()
        if index<2:
            self.session().stop()
        elif index==3:
            self.sender.cancel()

    def find_current(self):
        index=self.nav.currentIndex()
        if index==0:
            self.session().tree.search.setFocus()
        elif index==2:
            self.receiver.filters[-1].setFocus()
        elif index==4:
            self.diag.pages.setCurrentIndex(1)
            self.diag.filter.setFocus()

    def change_language(self,code):
        set_language(code)
        self.state["language"]=code
        self.settings.language.setCurrentIndex(self.settings.language.findData(code))
        for w in QApplication.allWidgets():
            refresh_widget(w)
        for i,key in enumerate(self.nav_keys):
            self.nav.setTabText(i,t(key))
        self.update_navigation()
        for i,key in enumerate(("tab.requests","tab.packets","tab.engines")):
            self.diag.pages.setTabText(i,t(key))
        for grid in self.findChildren(Grid):
            m=grid.model
            m.headerDataChanged.emit(Qt.Orientation.Horizontal,0,max(0,len(m.columns)-1))
            grid.fit_headers()
            grid.view.viewport().update()
        self.sender.reload_templates()
        for editor in self.findChildren(BindEditor):
            editor.table.setHorizontalHeaderLabels([header(k) for k in ("OID","Type","Value")])
        for s in self.sessions:
            s.refresh_profiles()
            s.log.setPlainText("\n".join(stamp+"  "+render(line) for stamp,line in s.log_lines))
            s.tree.selection(s.tree.tree.currentItem(),None)
            s.repaint_results()
            if s.tracker:
                s.tracker.chart.update()
        self.settings.refresh()
        self.receiver.refresh_filter()
        self.receiver.drain()
        self.diag.refresh_history()
        self.diag.inspect_packet()
        if self.manager:
            self.manager.refresh()
        self.statusBar().clearMessage()
        self.flush()
        self.save()

    def apply_theme(self):
        apply_style(self)
        for session in self.sessions:
            session.fit_oid_field()
        for grid in self.findChildren(Grid):
            grid.fit_headers()
        self.update_navigation()

    def show_help(self):
        dialog=HelpDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def update_navigation(self):
        available=self.centralWidget().contentsRect().width()-32
        compact=sum(self.nav.tabSizeHint(i).width() for i in range(self.nav.count()))>available
        self.nav.setVisible(not compact)
        self.nav_compact.setVisible(compact)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self.centralWidget() is not None:
            self.update_navigation()

    def remember(self,device):
        d=asdict(device)
        self.recent=[d,*[r for r in self.recent if (r["host"],r["port"],r["version"],r.get("username"))!=
                          (device.host,device.port,device.version,device.username)]][:20]
        self.settings.refresh()
        s=self.session()
        if s.form.device()==device:
            self.rename_session(s,device.host)

    def profiles_changed(self):
        self.settings.refresh()
        for s in self.sessions:
            s.refresh_profiles()
        self.save()

    def record(self,r):
        self.history=[*self.history[-299:],r]
        self.diag.refresh_history()
        self.save_timer.start()

    def trace_from_worker(self,frame,channel):
        frame["channel"]=channel
        with self.trace_lock:
            if not self.capture:
                frame.pop("_raw",None)
            self.pending.append(frame)

    def flush(self):
        with self.trace_lock:
            frames=list(self.pending)
            self.pending.clear()
        if frames:
            self.diag.add_packets(frames)
            for f in frames:
                if f["channel"] in ("Request","Polling","Comparison"):
                    self.engine_book.observe(f)
            if self.engine_book.dirty:
                rows=self.engine_book.rows()
                self.diag.engines.model.replace([{**r,"Status":t(ENGINE_STATUS[r["Status"]])} for r in rows])
                if any(r["Status"]=="Duplicate engine ID" for r in rows):
                    self.statusBar().showMessage(tr('status.duplicate_hint'),12000)
                self.engine_book.dirty=False
        self.indicator.setText(self.receiver.status.text())

    def purge_raw(self):
        with self.trace_lock:
            for f in self.pending:
                f.pop("_raw",None)
        for r in self.diag.packets.model.rows:
            r["_frame"].pop("_raw",None)
        self.diag.inspect_packet()

    def manage_mibs(self):
        if self.manager is None:
            self.manager=MibManager(self)
        self.manager.show()
        self.manager.raise_()
        self.manager.activateWindow()

    def apply_catalog_filters(self):
        self.catalog=Catalog(self.catalog.doc,self.excluded,self.standard_mibs)
        self.library.doc=self.catalog.doc
        self.catalog_changed()

    def catalog_changed(self):
        self.settings.mib_validation.setCurrentIndex(int(self.library.state["validation"]=="compatibility"))
        with QSignalBlocker(self.settings.mib_mode):
            self.settings.mib_mode.setCurrentIndex(int(self.standard_mibs))
        for s in self.sessions:
            s.tree.rebuild()
            s.update_table_hint()
            for r in s.results.model.rows:
                r["Name"]=self.catalog.label(r["_bind"].oid,r.get("_module"))
            s.repaint_results()
        if self.manager:
            self.manager.refresh()
        self.receiver.refresh_filter()
        self.save_timer.start()

    def set_mib_validation(self,mode):
        if self.mib_job:
            self.statusBar().showMessage(t("status.import_busy"),4000)
            return False
        self.library.state["validation"]=mode
        self.load_mibs([])
        return True

    def load_mibs(self,paths,recursive=True,load_names=(),rescan=False,standards=None):
        if self.closing:
            return
        if self.mib_job:
            self.statusBar().showMessage(tr('status.import_busy'),4000)
            return
        self.mib_cancel=threading.Event()
        state=self.library.state.copy()
        state={**state,"roots":sorted(set(state["roots"])|set(load_names)),
               "excluded":sorted(set(state["excluded"])-set(load_names))}
        if rescan:
            state["pins"]={}
        cancel=self.mib_cancel
        previous=self.catalog.doc
        root=self.store.root/"mibs"
        standards=self.standard_mibs if standards is None else standards
        def progress(stage,name,count):
            self.bridge.post(self.mib_step,cancel,stage,name,count)
        def compile_job():
            library=ModuleLibrary(root,state,previous,cancel,progress)
            library.scan(paths,recursive,standards)
            # Old workspaces stored only file names. Recover their explicit roots once.
            if self.sources and not state["roots"]:
                library.state["roots"]=sorted(n for n,r in library.selected.items() if r.origin=="user")
            catalog=library.compile(standards)
            library.checkpoint()
            return library,catalog
        self.statusBar().showMessage(tr('status.compiling'))
        def finish(value,error):
            self.mib_job=None
            if self.closing:
                return
            self.settings.mib_mode.setEnabled(True)
            self.settings.mib_mode.setCurrentIndex(int(self.standard_mibs))
            if cancel.is_set():
                self.statusBar().showMessage(tr("status.stopped"))
                if self.manager:
                    self.manager.busy(False)
                return
            if error:
                self.statusBar().showMessage(error)
                if self.manager:
                    self.manager.log.setPlainText(error)
                    self.manager.busy(False)
                return
            self.library,self.catalog=value
            self.standard_mibs=standards
            self.excluded=set(self.library.state["excluded"])
            self.sources={original:cached for cached,original in self.library.state["files"].items()}
            self.catalog_changed()
            count=len(self.catalog.doc["problems"])+len(self.catalog.doc.get("warnings",[]))
            self.statusBar().showMessage(t("status.import_result",count=len(self.catalog.modules),issues=count),6000)
            if count:
                self.manage_mibs()
            if self.manager:
                self.manager.busy(False)
        self.mib_job=self.bridge.submit(asyncio.to_thread(compile_job),finish)
        self.settings.mib_mode.setEnabled(False)
        if self.manager:
            self.manager.busy(True)

    def mib_step(self,cancel,stage,name,count):
        if self.closing or not self.mib_job or cancel is not self.mib_cancel or cancel.is_set():
            return
        self.mib_progress=t("mib.progress",stage=t("mib.stage."+stage),module=Path(name).name,count=count)
        self.statusBar().showMessage(self.mib_progress)
        if self.manager:
            bind(self.manager.progress,"setText",self.mib_progress)

    def remove_mib_modules(self,names,callback):
        state=deepcopy(self.library.state)
        previous=self.library.doc
        versions={n:list(items) for n,items in self.library.records.items()}
        def remove():
            library=ModuleLibrary(self.store.root/"mibs",state,deepcopy(previous))
            library.records=versions
            result=library.remove(names)
            return library,result
        def finish(value,error):
            self.mib_job=None
            self.mib_deleting=False
            if error:
                if self.manager:
                    self.manager.busy(False)
                    self.manager.log.setPlainText(error)
            else:
                self.library,result=value
                self.excluded=set(self.library.state["excluded"])
                self.sources={original:cached for cached,original in self.library.state["files"].items()}
                self.catalog=Catalog(self.library.doc)
                self.catalog_changed()
                self.save()
                callback(*result)
            if self.close_after_mibs:
                QTimer.singleShot(0,self.close)
        self.mib_deleting=True
        self.mib_job=self.bridge.submit(asyncio.to_thread(remove),finish)
        if self.manager:
            self.manager.busy(True)
            self.manager.stop.setEnabled(False)
            bind(self.manager.progress,"setText",t("mib.removing"))

    def dragEnterEvent(self,event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self,event):
        self.load_mibs([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])
        event.acceptProposedAction()

    def save(self,quiet=False,required=False):
        if self.comparison:
            self.state["comparison"]=self.comparison.settings()
        self.state.update(geometry=bytes(self.saveGeometry().toBase64()).decode(),page=self.nav.currentIndex(),
            profiles=self.profiles,history=self.history,recent=self.recent,templates=self.templates,
            sources=self.sources,excluded=sorted(self.excluded),standard_mibs=self.standard_mibs,
            mib_library=self.library.state,
            receiver=self.receiver.snapshot(),sender=self.sender.snapshot(),active=self.session_bar.currentIndex(),
            trace_split=state_of(self.diag.split),
            grid_headers={name:grid.save_header() for name,grid in self.fixed_grids.items()},
            sessions=[{**s.snapshot(),"title":self.session_bar.tabText(i)} for i,s in enumerate(self.sessions)])
        try:
            self.store.save(self.state)
        except OSError as exc:
            if required:
                raise
            self.statusBar().showMessage(str(exc))
            if not quiet:
                warn(self,exc)

    def closeEvent(self,event):
        if self.mib_deleting and self.mib_job:
            self.close_after_mibs=True
            event.ignore()
            return
        if not self.closing:
            self.closing=True
            self.mib_cancel.set()
            self.save_timer.stop()
            self.save()
            self.trace_timer.stop()
            if self.comparison:
                self.comparison.cancel()
            for s in self.sessions:
                if s.tracker:
                    s.tracker.halt()
                s.stop()
                self.reset_client(s)
            self.sender.cancel()
            self.receiver.shutdown()
            self.bridge.close()
        event.accept()

