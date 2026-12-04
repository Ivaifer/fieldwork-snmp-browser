from .i18n import t, bind, header, render
from dataclasses import asdict
import json
from pathlib import Path

from PySide6.QtCore import Qt,QByteArray
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QInputDialog, QMessageBox, QPlainTextEdit, QSplitter, QTabWidget,
    QVBoxLayout, QWidget
)
from .browser import OPTIONAL_RESULT_COLS,restore_split,state_of
from .diagnostics import write_pcap
from .presentation import packet_text
from .domain import Device
from .storage import export_profiles,import_profiles
from .widgets import check, Grid, btn, card, column, combo, field, guarded, label, line, row, spin, tr, wrapping_row
from .setup import MIB_MODES, appearance_controls, appearance_values


from .mib_manager import MibManager


class HistoryPage(QWidget):
    def __init__(self,main):
        super().__init__()
        self.main=main
        self.requests=Grid(("Timestamp","Device","Operation","OID","OIDs","Elapsed","Status","Complete","Reason","Outcome","Attempts","Retained"))
        self.requests.widths(210,180,125,310,75,100,315,145,240,175,110,110)
        self.packets=Grid(("Timestamp","Direction","Source","Destination","Version","PDU","Request ID","Message ID","Bytes","RTT","Retry","Status"))
        self.packets.widths(120,80,170,170,85,190,110,110,75,80,65,180)
        self.detail=QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setProperty("mono",True)
        self.packets.view.selectionModel().currentChanged.connect(self.inspect_packet)
        self.filter=line(placeholder='hint.packet_filter')
        self.filter.textChanged.connect(self.packets.proxy.setFilterFixedString)
        self.engines=Grid(("Device","Engine ID","Boots","Engine time","Last seen","Status"))
        self.engines.widths(180,335,95,120,220,280)
        self.pages=QTabWidget()
        self.pages.addTab(column(row(label('label.completed',"section"),None,btn('action.load_request',lambda:self.replay(False)),
                               btn('action.repeat',lambda:self.replay(True)),btn('action.export',self.requests.export)),(self.requests,1)),tr('tab.requests'))
        self.split=QSplitter(Qt.Orientation.Vertical)
        self.split.addWidget(self.packets)
        self.split.addWidget(column(label('label.packet',"section"),(self.detail,1)))
        restore_split(self.split,main.state,"trace_split",[390,210])
        self.pages.addTab(column(row((self.filter,1),btn('action.export_log',guarded(self,self.export_log)),
                                     btn('action.export_pcap',guarded(self,self.export_pcap))), (self.split,1)),tr('tab.packets'))
        self.pages.addTab(column(row(label('label.engines',"section"),None,btn('action.rediscover',guarded(self,self.rediscover)),
                                     btn('action.clear_cache',guarded(self,self.clear_cache))), (self.engines,1)),tr('tab.engines'))
        lay=QVBoxLayout(self)
        lay.setContentsMargins(0,0,0,0)
        lay.addWidget(label('label.history',"heading"))
        lay.addWidget(self.pages,1)
        self.refresh_history()

    def refresh_history(self):
        self.requests.model.replace([{"Timestamp":r["timestamp"],"Device":f"{r['device']['host']}:{r['device']['port']}",
            "Operation":r["operation"],"OID":r["oid"],"OIDs":r["count"],"Elapsed":t("unit.ms",ms=r["elapsed"]),
            "Status":r["status"],"Complete":t("walk.unknown") if "complete" not in r else t("walk.complete" if r["complete"] else "walk.partial"),
            "Reason":t("walk.reason."+r["reason"]) if r.get("reason") else "",
            "Outcome":t("set.outcome."+r["outcome"]) if r.get("outcome") else "",
            "Attempts":r.get("attempts",""),"Retained":r.get("retained",""),"_request":r} for r in reversed(self.main.history)])

    def replay(self,run):
        if record:=self.requests.current():
            r=record["_request"]
            s=self.main.session()
            if s.task:
                s=self.main.new_session()
            self.main.navigate(0)
            s.form.set_device(Device(**r["device"]))
            s.op.setCurrentText(r["operation"])
            s.oid.setText(r["oid"])
            s.non.setValue(r["non"])
            s.rep.setValue(r["rep"])
            s.set_values=r.get("values",[])
            if run:
                guarded(self,s.execute)()

    def add_packets(self,frames):
        def ep(data):
            return f"{data[0]}:{data[1]}"
        records=[{"Timestamp":f["timestamp"][11:23],"Direction":f["direction"],"Source":ep(f["source"]),
                  "Destination":ep(f["destination"]),"Version":f.get("version",""),"PDU":f.get("pdu",""),
                  "Request ID":f.get("request_id",""),"Message ID":f.get("message_id",""),"Bytes":f["bytes"],
                  "RTT":f.get("rtt_ms",""),"Retry":f.get("retry",""),"Status":f.get("issue") or f.get("report") or f.get("discovery") or "OK",
                  "_frame":f} for f in frames]
        self.packets.model.append(records,1500)

    def inspect_packet(self,*args):
        if r:=self.packets.current():
            f=r["_frame"]
            self.detail.setPlainText(packet_text(f))

    def export_log(self):
        path,_=QFileDialog.getSaveFileName(self,tr('dialog.export_log'),"diagnostics.json","JSON (*.json)")
        if path:
            packets=[{k:v for k,v in r["_frame"].items() if not k.startswith("_")} for r in self.packets.model.rows]
            requests=[{k:r[k] for k in self.requests.model.columns} for r in self.requests.model.rows]
            Path(path).write_text(json.dumps({"requests":requests,"packets":packets},indent=2,ensure_ascii=False),"utf-8")

    def export_pcap(self):
        frames=[r["_frame"] for r in self.packets.model.rows if "_raw" in r["_frame"]]
        if not frames:
            raise ValueError(t('error.enable_capture'))
        path,_=QFileDialog.getSaveFileName(self,tr('dialog.export_raw'),"fieldwork.pcap","PCAP (*.pcap)")
        if path:
            write_pcap(path,frames)

    def rediscover(self):
        s=self.main.session()
        if s.task or s.form.device().version!="v3":
            raise ValueError(t('error.idle_v3'))
        self.main.reset_client(s)
        self.main.navigate(0)
        s.oid.setText("1.3.6.1.6.3.10.2.1.1.0")
        s.execute("GET")

    def clear_cache(self):
        if any(s.task for s in self.main.sessions):
            raise ValueError(t('error.active'))
        for s in self.main.sessions:
            self.main.reset_client(s)
        self.main.engine_book.clear()
        self.engines.model.replace([])


class SettingsPage(QWidget):
    def __init__(self,main):
        super().__init__()
        self.main=main
        self.theme,self.size,self.scale=appearance_controls(main.state)
        self.raw=check("label.raw")
        self.raw.setChecked(False)
        self.raw.toggled.connect(self.capture_change)
        self.profile_grid=Grid(("Name","Device","Port","Version","Favorite","Username"))
        self.profile_grid.widths(240,215,95,105,110,180)
        from .i18n import CATALOGS, language
        self.language=combo([])
        for code,resources in CATALOGS.items():
            self.language.addItem(resources["language.native"],code)
        self.language.setCurrentIndex(self.language.findData(language))
        self.language.activated.connect(lambda i:main.change_language(self.language.itemData(i)))
        self.recent=combo([])
        self.recent.activated.connect(self.open_recent)
        lay=QVBoxLayout(self)
        lay.setContentsMargins(0,0,0,0)
        lay.addWidget(label('nav.settings',"heading"))
        lay.addWidget(card(column(label('label.appearance',"section"),
            wrapping_row(field('label.language',self.language),field('label.theme',self.theme),field('label.font',self.size),
                         field('label.scale',self.scale),btn('action.apply_style',self.apply)))))
        note=label('hint.raw',"hint")
        note.setWordWrap(True)
        lay.addWidget(card(column(label('label.packet_diagnostics',"section"),self.raw,note)))
        self.result_columns={}
        for name in OPTIONAL_RESULT_COLS:
            visible=bind(QCheckBox(),"setText",header(name))
            visible.setChecked(name not in main.state.get("hidden_result_columns",[]))
            visible.toggled.connect(self.change_result_columns)
            self.result_columns[name]=visible
        lay.addWidget(card(column(label("label.result_columns","section"),wrapping_row(*self.result_columns.values()))))
        self.walk_limit=spin(1,1000000,main.state.get("walk_limit",100000))
        self.walk_seconds=spin(1,86400,main.state.get("walk_seconds",900))
        self.mib_validation=combo(("mib.mode.strict","mib.mode.compatibility"))
        self.mib_validation.setCurrentIndex(int(main.library.state["validation"]=="compatibility"))
        self.mib_validation.activated.connect(lambda i:main.set_mib_validation(("strict","compatibility")[i]))
        self.mib_mode=combo(MIB_MODES)
        self.mib_mode.setCurrentIndex(int(main.standard_mibs))
        self.mib_mode.activated.connect(self.change_mib_mode)
        self.walk_limit.valueChanged.connect(lambda value:main.state.update(walk_limit=value))
        self.walk_seconds.valueChanged.connect(lambda value:main.state.update(walk_seconds=value))
        lay.addWidget(card(column(label("walk.limits","section"),wrapping_row(field("walk.max_oids",self.walk_limit),
            field("walk.max_seconds",self.walk_seconds)))))
        mib_hint=label("setup.mib_hint","hint")
        mib_hint.setWordWrap(True)
        lay.addWidget(card(column(label("label.browser","section"),
            wrapping_row(field("mib.mode",self.mib_mode),field("mib.validation",self.mib_validation)),mib_hint)))
        lay.addWidget(wrapping_row((label('label.profiles',"section"),1),self.recent,btn('action.save_current',self.save_current),
                          btn('action.open_tab',self.open_profile)))
        lay.addWidget(self.profile_grid,1)
        lay.addWidget(wrapping_row(btn('action.favorite',self.favorite),btn('action.duplicate',self.duplicate),btn('action.remove',self.remove),
                                   btn('action.import',guarded(self,self.import_file)),btn('action.export',guarded(self,self.export_file))))
        self.refresh()

    def capture_change(self,enabled):
        self.main.capture=enabled
        if not enabled:
            self.main.purge_raw()

    def change_result_columns(self):
        self.main.state["hidden_result_columns"]=[name for name,control in self.result_columns.items()
                                                 if not control.isChecked()]
        for session in self.main.sessions:
            session.apply_result_columns()
        self.main.save_timer.start()

    def apply(self):
        self.main.state.update(appearance_values(self.theme,self.size,self.scale))
        self.main.apply_theme()
        self.main.save()

    def change_mib_mode(self, index):
        if bool(index)!=self.main.standard_mibs:
            self.main.load_mibs([],standards=bool(index))
        if not self.main.mib_job:
            self.mib_mode.setCurrentIndex(int(self.main.standard_mibs))

    def refresh(self):
        self.profile_grid.model.replace([{"Name":i["name"],"Device":i["device"]["host"],"Port":i["device"]["port"],
            "Version":i["device"]["version"],"Favorite":"★" if i.get("favorite") else "","Username":i["device"].get("username",""),
            "_item":i} for i in self.main.profiles])
        self.recent.clear()
        self.recent.addItem(tr('choice.recent'),None)
        for d in self.main.recent:
            self.recent.addItem(f"{d['host']}:{d['port']}  ·  {d['version']}",d)

    def open_recent(self,index):
        if data:=self.recent.itemData(index):
            self.main.new_session({"device":data})
            self.main.navigate(0)

    def open_profile(self):
        if r:=self.profile_grid.current():
            s=self.main.new_session({"device":r["_item"]["device"]})
            self.main.rename_session(s,r["Name"])
            self.main.navigate(0)

    def save_current(self):
        dev=self.main.session().form.device()
        name,ok=QInputDialog.getText(self,tr('dialog.save_profile'),tr('dialog.device_name'),text=dev.host)
        if ok and name.strip():
            name=name.strip()
            item=next((p for p in self.main.profiles if p["name"]==name),None)
            if item:
                item["device"]=asdict(dev)
            else:
                self.main.profiles.append({"name":name,"device":asdict(dev),"favorite":False})
            self.main.profiles_changed()

    def favorite(self):
        if r:=self.profile_grid.current():
            r["_item"]["favorite"]=not r["_item"].get("favorite")
            self.main.profiles_changed()

    def duplicate(self):
        if r:=self.profile_grid.current():
            name=str(t("choice.copy",name=r["Name"]))
            while any(p["name"]==name for p in self.main.profiles):
                name=str(t("choice.copy",name=name))
            self.main.profiles.append({**r["_item"],"name":name,"device":dict(r["_item"]["device"])})
            self.main.profiles_changed()

    def remove(self):
        if r:=self.profile_grid.current():
            self.main.profiles.remove(r["_item"])
            self.main.profiles_changed()

    def export_file(self):
        path,_=QFileDialog.getSaveFileName(self,tr('dialog.export_profiles'),"profiles.json","JSON (*.json)")
        if path:
            choice=QMessageBox.question(self,tr('dialog.credentials'),
                tr('dialog.credentials_text'))
            export_profiles(path,self.main.profiles,choice==QMessageBox.StandardButton.Yes)

    def import_file(self):
        path,_=QFileDialog.getOpenFileName(self,tr('dialog.import_profiles'),"","JSON (*.json)")
        if path:
            entries=import_profiles(path)
            for profile in entries:
                name=profile["name"]
                n=2
                while any(p["name"]==profile["name"] for p in self.main.profiles):
                    profile["name"]=f"{name} ({n})"
                    n+=1
                self.main.profiles.append(profile)
            self.main.profiles_changed()

