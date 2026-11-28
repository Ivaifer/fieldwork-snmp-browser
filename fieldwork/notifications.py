from .i18n import t, bind, header
import asyncio
from collections import deque
from dataclasses import asdict
from threading import Lock

from PySide6.QtCore import Qt,QTimer
from PySide6.QtNetwork import QNetworkInterface
from PySide6.QtWidgets import (
    QDialog, QInputDialog, QLineEdit, QPlainTextEdit, QSplitter, QVBoxLayout, QWidget
)
from .browser import restore_split,state_of
from .domain import COLD_START,Device,LEVELS,AUTH,PRIV,dotted,engine_bytes,now
from .presentation import detail_lines
from .network import Client,Receiver,ReceiverUser
from .widgets import (
    check, BindEditor, DeviceForm, Grid, btn, card, column, combo, field, guarded, label, line,
    row, spin, tr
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
        dev=self.form.device().validate()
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


class ReceiverPage(QWidget):
    def __init__(self,main,data):
        super().__init__()
        self.main=main
        ips=sorted({a.toString() for a in QNetworkInterface.allAddresses()})
        self.address=combo(list(dict.fromkeys(["0.0.0.0","127.0.0.1","::",*ips])))
        self.address.setEditable(True)
        self.address.setCurrentText(data.get("address","0.0.0.0"))
        self.port=spin(1,65535,data.get("port",162))
        self.community=line(data.get("community","public"),secret=True)
        self.users=list(data.get("users",[]))
        self.usm=btn('action.users',self.edit_users)
        self.start=btn('action.start_listener',guarded(self,self.listen),"primary")
        self.stop=btn('action.stop',self.shutdown)
        self.stop.setEnabled(False)
        self.status=label('status.stopped',"hint")
        self.stats=label("","hint")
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
        lay.addWidget(row(label('label.receiver',"heading"),None,self.status))
        self.settings=row((field('label.listen',self.address),3),(field('label.port',self.port),1),
                          (field('label.community',self.community),2),self.usm,self.start,self.stop)
        lay.addWidget(card(self.settings))
        lay.addWidget(row(self.stats,None,self.reveal,btn('action.export',self.grid.export)))
        lay.addWidget(row(*[(w,1) for w in self.filters]))
        lay.addWidget(self.split,1)
        self.receiver=None
        self.pending=deque(maxlen=5000)
        self.records=deque(maxlen=5000)
        self.lock=Lock()
        self.totals=[0,0,0]
        self.timer=QTimer(self,interval=160)
        self.timer.timeout.connect(self.drain)
        self.timer.start()
        self.drain()

    def snapshot(self):
        return {"address":self.address.currentText(),"port":self.port.value(),"community":self.community.text(),
                "users":self.users,"split":state_of(self.split)}

    def edit_users(self):
        dialog=QDialog(self)
        dialog.setWindowTitle(tr('dialog.users'))
        lay=QVBoxLayout(dialog)
        grid=Grid(("Username","Security level","Authoritative engine"))
        grid.widths(175,180,300)
        def refresh():
            grid.model.replace([{"Username":p["device"]["username"],"Security level":p["device"]["level"],
                                "Authoritative engine":p["peer"] or t("status.local_inform"),"_item":p} for p in self.users])
        refresh()
        user=line()
        level=combo(LEVELS)
        auth,priv=combo(AUTH),combo(PRIV)
        ap,pp=line(secret=True),line(secret=True)
        remote=line(placeholder='hint.remote',mono=True)
        ab,pb=row(field('label.auth',auth),field('label.auth_pass',ap)),row(field('label.priv',priv),field('label.priv_pass',pp))
        level.currentIndexChanged.connect(lambda i:(ab.setVisible(i>0),pb.setVisible(i==2)))
        ab.hide()
        pb.hide()
        def add():
            dev=Device(version="v3",username=user.text(),level=level.currentText(),auth=auth.currentData(),
                       auth_password=ap.text(),privacy=priv.currentData(),priv_password=pp.text()).validate()
            raw=engine_bytes(remote.text())
            peer=bytes(raw).hex().upper() if raw is not None else ""
            self.users[:]=[p for p in self.users if (p["device"]["username"],p["peer"])!=(dev.username,peer)]
            self.users.append({"device":asdict(dev),"peer":peer})
            refresh()
        def remove():
            if r:=grid.current():
                self.users.remove(r["_item"])
                refresh()
        lay.addWidget(label('label.local_engine',"fieldLabel"))
        identity=line(self.main.identity("receiver"),mono=True)
        identity.setReadOnly(True)
        lay.addWidget(identity)
        lay.addWidget(grid)
        lay.addWidget(row(field('label.user',user),field('label.level',level)))
        lay.addWidget(ab)
        lay.addWidget(pb)
        lay.addWidget(field('label.auth_engine',remote))
        lay.addWidget(row(btn('action.add_user',guarded(dialog,add)),btn('action.remove_selected',remove),None,btn('action.done',dialog.accept)))
        dialog.resize(690,550)
        dialog.exec()
        self.main.save()

    def notice(self,record):
        with self.lock:
            self.pending.append(record)
            self.totals[0]+=1
            self.totals[2]+=int(record["acknowledged"] is True)

    def trace(self,frame):
        if frame.get("issue") and frame["direction"]=="RX":
            with self.lock:
                self.totals[1]+=1
        self.main.trace_from_worker(frame,"Receiver")

    def listen(self):
        if self.receiver:
            return
        identity,boots=self.main.reserve_engine("receiver")
        self.receiver=Receiver(self.address.currentText(),self.port.value(),self.community.text(),
            [ReceiverUser(Device(**p["device"]),p["peer"]) for p in self.users],identity,self.notice,self.trace,
            lambda:self.main.capture,boots)
        self.controls(False)
        bind(self.status,"setText",t("status.starting"))
        def done(addr,error):
            if error:
                self.receiver=None
                self.controls(True)
                bind(self.status,"setText",error)
            else:
                bind(self.status,"setText",t("status.listen",host=addr[0],port=addr[1]))
                self.stop.setEnabled(True)
        self.main.bridge.submit(self.receiver.listen(),done)

    def controls(self,enabled):
        for w in (self.address,self.port,self.community,self.start,self.usm):
            w.setEnabled(enabled)

    def shutdown(self):
        if self.receiver:
            self.main.bridge.loop.call_soon_threadsafe(self.receiver.close)
            self.receiver=None
        self.stop.setEnabled(False)
        self.controls(True)
        bind(self.status,"setText",t("status.stopped"))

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
        bind(self.stats,"setText",t("status.counters",total=total,ack=ack,errors=error))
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

