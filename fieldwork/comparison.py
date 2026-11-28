"""Compare completed requests or read the same OIDs on two open connections."""
import asyncio
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog, QStackedWidget, QVBoxLayout

from .i18n import bind, t
from .network import Client
from .observations import Snapshot, diff_snapshots, endpoint, load_snapshot, save_snapshot
from .widgets import Grid, btn, check, column, combo, dialog_view_state, field, guarded, label, line, restore_dialog_view, row, scrolled


def selector():
    choice=QComboBox()
    choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    choice.setMinimumContentsLength(14)
    choice.currentTextChanged.connect(choice.setToolTip)
    return choice


def fill_choice(choice, items, preferred):
    with QSignalBlocker(choice):
        choice.clear()
        for caption, value in items:
            choice.addItem(caption, value)
        index=next((i for i,(_,value) in enumerate(items) if value is preferred),-1)
        choice.setCurrentIndex(index)
        choice.setToolTip(choice.currentText())


class ComparisonDialog(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.main=main
        bind(self,"setWindowTitle",t("diff.title"))
        self.mode=combo(("diff.saved","diff.live"))
        self.left,self.right=selector(),selector()
        self.first_device,self.second_device=selector(),selector()
        self.oid=line(mono=True,placeholder="hint.oid")
        self.go=btn("diff.run",guarded(self,self.run),"primary")
        self.stop=btn("action.stop",self.cancel)
        self.only=check("diff.only")
        self.only.setChecked(True)
        self.grid=Grid(("OID","Left type","Left value","Right type","Right value","Status"))
        self.grid.widths(240,135,230,135,230,140)
        self.status=label("diff.select","hint")
        self.status.setWordWrap(True)
        self.pages=QStackedWidget()
        self.pages.addWidget(column(row((field("diff.left",self.left),1),(field("diff.right",self.right),1)),
            row(btn("diff.open",guarded(self,self.open_file)),btn("diff.save_left",guarded(self,lambda:self.save_file(self.left))),
                btn("diff.save_right",guarded(self,lambda:self.save_file(self.right))),None)))
        self.pages.addWidget(column(row((field("diff.left_device",self.first_device),1),
                                       (field("diff.right_device",self.second_device),1)),field("label.oid",self.oid)))
        content=column(field("diff.source",self.mode),self.pages,
                       row(self.go,self.stop,self.only,None,btn("action.export",self.grid.export)),
                       (self.grid,1),self.status)
        layout=QVBoxLayout(self)
        layout.addWidget(scrolled(content))
        self.resize(1180,640)
        settings=main.state.get("comparison",{})
        restore_dialog_view(self,self.grid,settings)
        self.only.setChecked(settings.get("only_changes",True))
        self.generation=0
        self.task=None
        self.rows=[]
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.only.toggled.connect(self.filter_rows)
        for choice in (self.left,self.right,self.first_device,self.second_device):
            choice.currentIndexChanged.connect(self.invalidate)
        self.oid.textChanged.connect(self.invalidate)
        self.controls(False)

    def controls(self, busy):
        self.mode.setEnabled(not busy)
        self.pages.setEnabled(not busy)
        self.go.setEnabled(not busy)
        self.stop.setEnabled(busy)

    def mode_changed(self, index):
        self.pages.setCurrentIndex(index)
        self.invalidate()

    def invalidate(self, *_):
        self.rows=[]
        self.grid.model.replace([])
        bind(self.status,"setText",t("diff.select" if not self.mode.currentIndex() else "diff.choose_devices"))

    def filter_rows(self, *_):
        selected=[r for r in self.rows if r["_kind"]!="equal"] if self.only.isChecked() else self.rows
        self.grid.model.replace(selected)

    def refresh_sources(self, preferred=None):
        captures=self.main.captures
        left=self.left.currentData()
        right=self.right.currentData()
        a=left if left in captures else (captures[-2] if len(captures)>1 else None)
        b=right if right in captures else (captures[-1] if captures else None)
        if left is None and len(captures)>1 and a is b:
            a,b=captures[-2:]
        if preferred:
            a,b=preferred
        items=[(s.caption(),s) for s in reversed(captures)]
        changed=left is not a or right is not b
        fill_choice(self.left,items,a)
        fill_choice(self.right,items,b)
        if changed and not self.mode.currentIndex() and not self.task:
            self.invalidate()

    def refresh_devices(self):
        sessions=self.main.sessions
        left=self.first_device.currentData()
        right=self.second_device.currentData()
        a=left if left in sessions else self.main.session()
        b=right if right in sessions and right is not a else next((s for s in sessions if s is not a),None)
        items=[(f"{self.main.session_bar.tabText(i)}   ·   {endpoint(s.form.device())}   {s.form.device().version}",s)
               for i,s in enumerate(sessions)]
        fill_choice(self.first_device,items,a)
        fill_choice(self.second_device,items,b)
        if (a is not left or b is not right) and self.mode.currentIndex() and not self.task:
            self.invalidate()

    def prepare(self):
        if not self.task:
            self.refresh_sources()
            self.refresh_devices()
            if not self.oid.text():
                self.oid.setText(self.main.session().oid.text())
        self.show()
        self.raise_()
        self.activateWindow()

    def launch(self, coro, callback):
        self.generation+=1
        generation=self.generation
        self.controls(True)
        bind(self.status,"setText",t("diff.working"))
        def done(value,error):
            if generation!=self.generation or self.main.closing:
                return
            self.task=None
            self.controls(False)
            if error:
                bind(self.status,"setText",error)
            else:
                callback(value)
        self.task=self.main.bridge.submit(coro,done)

    def run(self):
        if self.task:
            return
        live=bool(self.mode.currentIndex())
        if live:
            a,b=self.first_device.currentData(),self.second_device.currentData()
            if a not in self.main.sessions or b not in self.main.sessions or a is b:
                raise ValueError(t("diff.two_devices"))
            devices=[s.form.device().validate() for s in (a,b)]
            roots=tuple(dict.fromkeys(self.main.catalog.resolve(o.strip()) for o in self.oid.text().split(",")))
        else:
            left,right=self.left.currentData(),self.right.currentData()
            if left is None or right is None or left is right:
                raise ValueError(t("diff.two_snapshots"))
        self.rows=[]
        self.grid.model.replace([])
        async def fetch(device):
            client=Client(device,lambda f:self.main.trace_from_worker(f,"Comparison"),lambda:self.main.capture)
            values=[]
            try:
                await client.execute("GET",roots,lambda page,ms:values.extend(page))
                return Snapshot.capture(device,"GET",roots,values)
            finally:
                client.close()
        async def compare():
            if live:
                tasks=[asyncio.create_task(fetch(d)) for d in devices]
                try:
                    pair=await asyncio.gather(*tasks)
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks,return_exceptions=True)
            else:
                pair=(left,right)
            rows,counts=await asyncio.to_thread(diff_snapshots,*pair)
            return pair,rows,counts
        def show(value):
            pair,rows,counts=value
            if live:
                for snapshot in pair:
                    self.main.add_capture(snapshot)
                self.refresh_sources(pair)
            self.rows=rows
            self.filter_rows()
            bind(self.status,"setText",t("diff.summary",**{k:counts[k] for k in ("changed","added","removed","equal")}))
        self.launch(compare(),show)

    def open_file(self):
        path,_=QFileDialog.getOpenFileName(self,t("diff.open"),"",t("diff.files"))
        if path:
            old=self.left.currentData() or self.right.currentData()
            def opened(snapshot):
                self.main.add_capture(snapshot)
                self.refresh_sources((old,snapshot))
                bind(self.status,"setText",t("diff.opened",name=Path(path).name))
            self.launch(asyncio.to_thread(load_snapshot,path),opened)

    def save_file(self, choice):
        snapshot=choice.currentData()
        if snapshot is None:
            raise ValueError(t("diff.choose_one"))
        path,_=QFileDialog.getSaveFileName(self,t("diff.save"),"walk.fwsnap",t("diff.files"))
        if path:
            self.launch(asyncio.to_thread(save_snapshot,path,snapshot),
                        lambda _:bind(self.status,"setText",t("diff.written",name=Path(path).name)))

    def settings(self):
        return {**dialog_view_state(self,self.grid),"only_changes":self.only.isChecked()}

    def cancel(self):
        if not self.task:
            return
        self.generation+=1
        self.task.cancel()
        self.task=None
        self.controls(False)
        bind(self.status,"setText",t("status.stopped"))

    def done(self, result):
        self.cancel()
        super().done(result)

