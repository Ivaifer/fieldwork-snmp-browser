from .i18n import t, bind, header
import asyncio
from collections import deque
from dataclasses import asdict
from threading import Lock

from PySide6.QtCore import Qt,QTimer
from PySide6.QtNetwork import QNetworkInterface
from PySide6.QtWidgets import (
    QComboBox, QDialog, QInputDialog, QLineEdit, QMessageBox, QPlainTextEdit, QSplitter, QVBoxLayout, QWidget
)
from .browser import restore_split,state_of
from .domain import COLD_START,Device,LEVELS,AUTH,PRIV,dotted,engine_bytes,now
from .presentation import detail_lines
from .network import Client,Receiver,ReceiverUser
from .widgets import (
    check, BindEditor, DeviceForm, Grid, btn, card, column, combo, field, guarded, label, line,
    row, secret_field, secret_toggle, spin, tr, warn, wrapping_row
)


class SenderPage(QWidget):
    def __init__(self,main,data):
        super().__init__()
        self.main=main
        self.form=DeviceForm(Device(port=162))
        self.kind=combo(("Trap","Inform"))
        self.oid=line(COLD_START,mono=True)
        self.up=line("0",mono=True)
        self.times=spin(1,10000,1)
        self.delay=spin(.1,86400,1,True)
        bind(self.delay,"setSuffix",t("unit.seconds"))
        self.agent=line("0.0.0.0",mono=True)
        self.enterprise=line(placeholder='hint.enterprise',mono=True)
        self.v1=row(field('label.agent',self.agent),field('label.enterprise',self.enterprise))
        self.local_id=line(main.identity("sender"),mono=True)
        self.local_id.setReadOnly(True)
        self.authority=field("label.sender_engine",self.local_id)
        self.form.version.currentTextChanged.connect(self.options)
        self.kind.currentIndexChanged.connect(self.options)
        self.editor=BindEditor()
        self.templates=combo([])
        self.templates.activated.connect(self.load_template)
        self.output=Grid(("Timestamp","Destination","Type","Response Time","Status"))
        self.output.widths(240,210,125,155,510)
        self.go=btn('action.send',guarded(self,self.send),"primary")
        self.stop=btn('action.stop',self.cancel)
        self.stop.setEnabled(False)
        header=row(label('label.sender',"heading"),None,self.templates,btn('action.save_template',self.save_template))
        inputs=column(card(self.form),row((field('label.notify_oid',self.oid),4),(field('col.type',self.kind),1),
                (field('label.uptime',self.up),2),field('label.count',self.times),field('label.interval',self.delay)),self.v1,
                self.authority,(self.editor,1),row(self.go,self.stop,None))
        self.split=QSplitter(Qt.Orientation.Vertical)
        self.split.addWidget(inputs)
        self.split.addWidget(column(label('label.delivery',"section"),self.output))
        lay=QVBoxLayout(self)
        lay.setContentsMargins(0,0,0,0)
        lay.addWidget(header)
        lay.addWidget(self.split,1)
        self.task=None
        self.restore(data)
        self.reload_templates()
        restore_split(self.split,data,"split",[460,180])

    def options(self):
        v1=self.form.version.currentText()=="v1"
        self.kind.model().item(1).setEnabled(not v1)
        if v1:
            self.kind.setCurrentText("Trap")
        self.v1.setVisible(v1)
        self.authority.setVisible(self.form.version.currentText()=="v3" and self.kind.currentText()=="Trap")

    def snapshot(self):
        return {"device":asdict(self.form.device()),"kind":self.kind.currentText(),"oid":self.oid.text(),"uptime":self.up.text(),
                "count":self.times.value(),"interval":self.delay.value(),"values":self.editor.values(),
                "agent":self.agent.text(),"enterprise":self.enterprise.text(),"split":state_of(self.split)}

    def restore(self,data):
        self.form.set_device(Device(**data.get("device",{"port":162})))
        self.kind.setCurrentText(data.get("kind","Trap"))
        self.oid.setText(data.get("oid",COLD_START))
        self.up.setText(str(data.get("uptime","0")))
        self.times.setValue(data.get("count",1))
        self.delay.setValue(data.get("interval",1))
        self.agent.setText(data.get("agent","0.0.0.0"))
        self.enterprise.setText(data.get("enterprise",""))
        self.editor.set_values(data.get("values",[]))
        self.options()

    def reload_templates(self):
        self.templates.clear()
        self.templates.addItems([tr('choice.template'),*sorted(self.main.templates)])

    def save_template(self):
        name,ok=QInputDialog.getText(self,tr('dialog.save_template'),tr('dialog.template_name'))
        if ok and name.strip():
            self.main.templates[name.strip()]=self.snapshot()
            self.reload_templates()
            self.main.save()

    def load_template(self,index):
        if index:
            self.restore(self.main.templates[self.templates.itemText(index)])

    def send(self):
        if self.task:
            return
        data=self.snapshot()
        dev=self.form.validated_device()
        cat=self.main.catalog
        oid=cat.resolve(data["oid"])
        vals=[(cat.resolve(o),k,v) for o,k,v in data["values"]]
        uptime=int(data["uptime"])
        if not 0<=uptime<=0xffffffff:
            raise ValueError(t('error.uptime'))
        kind=data["kind"]
        identity,boots=self.main.reserve_engine("sender")
        self.go.setEnabled(False)
        self.stop.setEnabled(True)
        def add(status,ms=""):
            self.output.model.append([{"Timestamp":now(),"Destination":f"{dev.host}:{dev.port}","Type":kind,
                                       "Response Time":ms,"Status":status}],2000)
        async def run():
            client=Client(dev,lambda f:self.main.trace_from_worker(f,"Sender"),lambda:self.main.capture,identity,boots)
            try:
                for i in range(data["count"]):
                    ms=await client.notify(kind,oid,uptime,vals,data["agent"],data["enterprise"])
                    self.main.bridge.post(add,t("status.ack" if kind=="Inform" else "status.sent"),
                                          t("unit.ms",ms=ms) if kind=="Inform" else "")
                    if i+1<data["count"]:
                        await asyncio.sleep(data["interval"])
            finally:
                client.close()
        def done(_,error):
            self.task=None
            self.go.setEnabled(True)
            self.stop.setEnabled(False)
            if error:
                add(error)
        self.task=self.main.bridge.submit(run(),done)

    def cancel(self):
        if self.task:
            self.task.cancel()


class ReceiverUsersDialog(QDialog):
    def __init__(self, receiver):
        super().__init__(receiver)
        self.receiver = receiver
        bind(self,"setWindowTitle",t("dialog.users"))
        self.grid = Grid(("Username","Security level","Authoritative engine"))
        self.grid.widths(175,180,300)
        self.grid.view.doubleClicked.connect(guarded(self,self.edit_selected))
        self.user = line()
        self.level = combo(LEVELS)
        self.auth, self.priv = combo(AUTH), combo(PRIV)
        self.auth_password, self.priv_password = line(secret=True), line(secret=True)
        self.remote = line(placeholder="hint.remote",mono=True)
        bind(self.remote,"setToolTip",t("hint.remote"))
        auth_pass,self.auth_reveal=secret_field("label.auth_pass",self.auth_password)
        priv_pass,self.priv_reveal=secret_field("label.priv_pass",self.priv_password)
        auth_fields = wrapping_row(field("label.auth",self.auth),(auth_pass,1))
        priv_fields = wrapping_row(field("label.priv",self.priv),(priv_pass,1))
        def adjust_level(index):
            auth_fields.setVisible(index>0)
            priv_fields.setVisible(index==2)
            if index==0:
                self.auth_reveal.setChecked(False)
            if index!=2:
                self.priv_reveal.setChecked(False)
        self.level.currentIndexChanged.connect(adjust_level)
        auth_fields.hide()
        priv_fields.hide()
        identity = line(receiver.main.identity("receiver"),mono=True)
        identity.setReadOnly(True)
        self.save_user = btn("action.add_user",guarded(self,self.store_user))
        self.close_button = btn("action.done",self.accept)
        layout = QVBoxLayout(self)
        for widget in (field("label.local_engine",identity),self.grid,
                       wrapping_row((field("label.user",self.user),1),field("label.level",self.level)),
                       auth_fields,priv_fields,field("label.auth_engine",self.remote),
                       wrapping_row(self.save_user,btn("action.remove_selected",guarded(self,self.remove_selected)),
                                    self.close_button)):
            layout.addWidget(widget)
        self.edited = None
        self.clean = self.draft()
        self.refresh()
        self.resize(690,550)

    def draft(self):
        return (self.user.text(),self.level.currentData(),self.auth.currentData(),self.auth_password.text(),
                self.priv.currentData(),self.priv_password.text(),self.remote.text())

    def load_form(self, profile=None):
        device = Device(**profile["device"]) if profile else Device(version="v3")
        self.auth_reveal.setChecked(False)
        self.priv_reveal.setChecked(False)
        self.user.setText(device.username)
        self.level.setCurrentIndex(self.level.findData(device.level))
        self.auth.setCurrentIndex(self.auth.findData(device.auth))
        self.auth_password.setText(device.auth_password)
        self.priv.setCurrentIndex(self.priv.findData(device.privacy))
        self.priv_password.setText(device.priv_password)
        self.remote.setText(profile.get("peer","") if profile else "")
        self.edited = profile
        self.clean = self.draft()

    def refresh(self):
        self.grid.model.replace([{"Username":p["device"]["username"],"Security level":p["device"]["level"],
            "Authoritative engine":p.get("peer") or t("status.any_trap_engine"),"_item":p} for p in self.receiver.users])

    def commit(self, profiles):
        previous = self.receiver.users
        self.receiver.users = profiles
        try:
            self.receiver.main.save(required=True)
        except OSError:
            self.receiver.users = previous
            raise
        self.refresh()

    def store_user(self):
        user,level,auth,auth_password,priv,priv_password,remote = self.draft()
        device = Device(version="v3",username=user,level=level,auth=auth,auth_password=auth_password,
                        privacy=priv,priv_password=priv_password).validate()
        raw = engine_bytes(remote)
        peer = bytes(raw).hex().upper() if raw is not None else ""
        if peer == "0000000000":
            raise ValueError(t("error.reserved_sender_engine"))
        profiles = [p for p in self.receiver.users if p is not self.edited and
                    (p["device"]["username"],p.get("peer","")) != (user,peer)]
        profile = {"device":asdict(device),"peer":peer}
        self.commit([*profiles,profile])
        self.load_form()

    def remove_selected(self):
        if record := self.grid.current():
            profile = record["_item"]
            if profile is self.edited and not self.confirm_draft():
                return
            self.commit([p for p in self.receiver.users if p is not profile])
            if profile is self.edited:
                self.load_form()

    def edit_selected(self, *_):
        if (record := self.grid.current()) and self.confirm_draft():
            profile = record["_item"]
            if any(saved is profile for saved in self.receiver.users):
                self.load_form(profile)

    def confirm_draft(self):
        if self.draft() == self.clean:
            return True
        box = QMessageBox(QMessageBox.Icon.Warning,t("dialog.users"),t("dialog.unsaved_usm_user"),parent=self)
        save = box.addButton(t("action.save"),QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton(t("action.discard_user"),QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(t("action.cancel"),QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is save:
            try:
                self.store_user()
            except (ValueError,OSError) as exc:
                warn(self,exc)
                return False
            return True
        return box.clickedButton() is discard

    def done(self, result):
        if self.confirm_draft():
            super().done(result)


class ReceiverPage(QWidget):
    def __init__(self,main,data):
        super().__init__()
        self.main=main
        ips=sorted({a.toString() for a in QNetworkInterface.allAddresses()})
        self.address=combo(list(dict.fromkeys(["0.0.0.0","127.0.0.1","::",*ips])))
        self.address.setEditable(True)
        self.address.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.address.setMinimumContentsLength(8)
        self.address.setCurrentText(data.get("address","0.0.0.0"))
        self.port=spin(1,65535,data.get("port",162))
        self.community=line(data.get("community","public"),secret=True)
        self.community_visibility=secret_toggle(self.community)
        bind(self.community,"setAccessibleName",t("label.community"))
        self.users=list(data.get("users",[]))
        self.usm=btn('action.users',self.edit_users)
        self.start=btn('action.start_listener',guarded(self,self.listen),"primary")
        self.stop=btn('action.stop',self.shutdown)
        self.stop.setEnabled(False)
        self.status=label("status.listener_off","section")
        self.status.setWordWrap(True)
        self.stats=label("","hint")
        self.last_received=label("","hint")
        self.stats.setWordWrap(True)
        self.last_received.setWordWrap(True)
        self.grid=Grid(("Timestamp","Source","Version","Type","User / community","Security level","Trap OID","Name","Status"))
        self.grid.widths(205,180,90,95,165,150,230,230,145)
        self.reveal=check("label.show_community")
        self.reveal.toggled.connect(self.refresh_filter)
        self.details=QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setProperty("mono",True)
        self.grid.view.selectionModel().currentChanged.connect(self.selected)
        self.filters=[line(placeholder='label.source_ip'),combo(("choice.versions","v1","v2c","v3")),
                      combo(("choice.types","Trap","Inform")),line(placeholder='label.trap_oid'),line(placeholder='label.var_filter')]
        for control in self.filters:
            if isinstance(control,QLineEdit):
                control.textChanged.connect(self.refresh_filter)
            else:
                control.currentIndexChanged.connect(self.refresh_filter)
        self.split=QSplitter(Qt.Orientation.Vertical)
        self.split.addWidget(self.grid)
        self.split.addWidget(column(label('label.notice_details',"section"),(self.details,1)))
        restore_split(self.split,data,"split",[430,200])
        lay=QVBoxLayout(self)
        lay.setContentsMargins(0,0,0,0)
        self.heading=label("label.receiver","heading")
        self.heading.setWordWrap(True)
        lay.addWidget(wrapping_row((self.heading,1),self.usm))
        self.settings=wrapping_row((field('label.listen',self.address),3),(field('label.port',self.port),1),
                                   (field('label.community',row((self.community,1),self.community_visibility)),2))
        lay.addWidget(card(column(self.settings,wrapping_row(row(self.start,self.stop),(self.status,1)))))
        lay.addWidget(wrapping_row((self.stats,1),self.reveal,btn('action.export',self.grid.export)))
        lay.addWidget(self.last_received)
        lay.addWidget(wrapping_row(*[(w,1) for w in self.filters]))
        lay.addWidget(self.split,1)
        self.receiver=None
        self.listen_job=None
        self.pending=deque(maxlen=5000)
        self.records=deque(maxlen=5000)
        self.lock=Lock()
        self.totals=[0,0,0]
        self.latest=""
        self.timer=QTimer(self,interval=160)
        self.timer.timeout.connect(self.drain)
        self.timer.start()
        self.drain()

    def snapshot(self):
        return {"address":self.address.currentText(),"port":self.port.value(),"community":self.community.text(),
                "users":self.users,"split":state_of(self.split)}

    def edit_users(self):
        dialog=ReceiverUsersDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def notice(self,record):
        with self.lock:
            self.pending.append(record)
            self.totals[0]+=1
            self.totals[2]+=int(record["acknowledged"] is True)
            self.latest=record["timestamp"]

    def trace(self,frame):
        if frame.get("issue") and frame["direction"]=="RX":
            with self.lock:
                self.totals[1]+=1
        self.main.trace_from_worker(frame,"Receiver")

    def listen(self):
        if self.receiver:
            return
        identity,boots=self.main.reserve_engine("receiver")
        receiver=Receiver(self.address.currentText(),self.port.value(),self.community.text(),
            [ReceiverUser(Device(**p["device"]),p.get("peer","")) for p in self.users],identity,self.notice,self.trace,
            lambda:self.main.capture,boots)
        self.receiver=receiver
        self.controls(False)
        bind(self.status,"setText",t("status.starting"))
        def done(addr,error):
            if self.receiver is not receiver:
                return
            self.listen_job=None
            if error:
                self.receiver=None
                self.controls(True)
                bind(self.status,"setText",t("status.listener_failed",error=error))
            else:
                host=f"[{addr[0]}]" if ":" in addr[0] else addr[0]
                bind(self.status,"setText",t("status.listen",host=host,port=addr[1]))
                self.stop.setEnabled(True)
        self.listen_job=self.main.bridge.submit(receiver.listen(),done)

    def controls(self,enabled):
        for w in (self.address,self.port,self.community,self.start,self.usm):
            w.setEnabled(enabled)

    def shutdown(self):
        if self.listen_job:
            self.listen_job.cancel()
            self.listen_job=None
        if self.receiver:
            self.main.bridge.loop.call_soon_threadsafe(self.receiver.close)
            self.receiver=None
        self.stop.setEnabled(False)
        self.controls(True)
        bind(self.status,"setText",t("status.listener_off"))

    def displayed(self,r):
        ip,ver,kind,oid,content=self.filters
        if (ip.text().casefold() not in r["source"][0].casefold() or
            (ver.currentIndex() and ver.currentText()!=r["version"]) or (kind.currentIndex() and kind.currentText()!=r["kind"]) or
            oid.text() not in r["notification"]):
            return None
        cat=self.main.catalog
        name=cat.label(tuple(map(int,r["notification"].split(".")))) if r["notification"] else ""
        if content.text() and content.text().casefold() not in (name+" "+" ".join(dotted(b.oid)+" "+cat.present(b) for b in r["bindings"])).casefold():
            return None
        return {"Timestamp":r["timestamp"],"Source":f"{r['source'][0]}:{r['source'][1]}","Version":r["version"],
                "Type":r["kind"],"User / community":r["identity"] if r["version"]=="v3" or self.reveal.isChecked() else "••••",
                "Security level":r.get("level",""),"Trap OID":r["notification"],"Name":name,"Status":t("status.received" if r["acknowledged"] is None else ("status.ack" if r["acknowledged"] else "status.ack_failed")),"_notice":r}

    def drain(self):
        with self.lock:
            batch=list(self.pending)
            self.pending.clear()
            total,error,ack=self.totals
            latest=self.latest
        bind(self.stats,"setText",t("status.counters",total=total,ack=ack,errors=error))
        bind(self.last_received,"setText",t("status.last_notice",time=latest or "—"))
        if batch:
            self.records.extend(batch)
            self.grid.model.append([v for r in batch if (v:=self.displayed(r))],5000)
            filtered=any(w.text() if isinstance(w,QLineEdit) else w.currentIndex() for w in self.filters)
            if len(self.records)==5000 and filtered:
                self.refresh_filter()

    def refresh_filter(self):
        if hasattr(self,"records"):
            self.grid.model.replace([v for r in self.records if (v:=self.displayed(r))])
            self.details.clear()

    def selected(self,*args):
        if r:=self.grid.current():
            event=r["_notice"]
            lines=detail_lines(event)
            lines+=["",*[f"{dotted(b.oid)}   {b.type}   {self.main.catalog.present(b)}" for b in event["bindings"]]]
            self.details.setPlainText("\n".join(lines))

