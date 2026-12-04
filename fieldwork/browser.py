from .i18n import t, bind, render, pack, explain, header
import asyncio
import json
from dataclasses import asdict
from html import escape
import time

from PySide6.QtCore import Qt, QTimer, QByteArray
from PySide6.QtWidgets import (
    QApplication, QInputDialog, QMenu, QPlainTextEdit, QSplitter, QStackedWidget, QTextBrowser, QTreeWidget,
    QComboBox, QHeaderView, QStyle, QTreeWidgetItem, QVBoxLayout, QWidget
)
from .domain import Device, OPS, SYS_DESCR, dotted, now
from .network import Client,RequestError,OperationResult
from .observations import SNAPSHOT_BYTES, SNAPSHOT_LIMIT, Snapshot
from .polling import PollDialog
from .i18n import CATALOGS
from .widgets import (check,DeviceForm, Grid, btn, card, column, combo, edit_bindings, field, guarded, label,
                      line, row, spin, tr, wrapping_row)

RESULT_COLS = ("Number","Timestamp","Device","OID","Name","Type","Value","Response Time","Status","Complete","Reason")
OPTIONAL_RESULT_COLS = ("Response Time","Status","Complete","Reason")
TABLE_DEFAULT = "1.3.6.1.2.1.2.2"


def restore_split(w, state, key, sizes):
    w.setChildrenCollapsible(False)
    w.setSizes(sizes)
    if state.get(key):
        w.restoreState(QByteArray.fromBase64(state[key].encode()))


def state_of(widget):
    return bytes(widget.saveState().toBase64()).decode()


class MibTree(QWidget):
    def __init__(self, session):
        super().__init__()
        self.session = session
        self.search = line(placeholder='hint.mib_find')
        self.search.setClearButtonEnabled(True)
        self.mode = combo(("choice.hierarchy","choice.module"))
        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1,QHeaderView.ResizeMode.Fixed)
        self.tree.setColumnWidth(1,32)
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(17)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.context)
        self.tree.currentItemChanged.connect(self.selection)
        self.tree.itemDoubleClicked.connect(guarded(self,self.double_click))
        self.tree.itemClicked.connect(guarded(self,self.click))
        self.find_timer=QTimer(self,singleShot=True,interval=180)
        self.search.textChanged.connect(lambda _:self.find_timer.start())
        self.find_timer.timeout.connect(self.rebuild)
        self.mode.currentIndexChanged.connect(self.rebuild)
        lay=QVBoxLayout(self)
        lay.setContentsMargins(0,0,0,0)
        lay.addWidget(wrapping_row((label('label.browser',"section"),1),btn('action.manage',session.main.manage_mibs)))
        lay.addWidget(self.search)
        lay.addWidget(self.mode)
        lay.addWidget(self.tree,1)
        self.empty_hint=label("hint.mib_empty_library","hint")
        self.empty_hint.setWordWrap(True)
        lay.addWidget(self.empty_hint)
        self.count=label("","hint")
        lay.addWidget(self.count)

    def rebuild(self):
        catalog=self.session.main.catalog
        self.empty_hint.setVisible(not catalog.modules)
        self.tree.setUpdatesEnabled(False)
        self.tree.clear()
        q=self.search.text().strip().casefold()
        table_icon=self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView)
        tables={}
        def make(parent,text,node=None):
            item=QTreeWidgetItem(parent,[text])
            if node:
                item.setData(0,Qt.ItemDataRole.UserRole,node)
                item.setToolTip(0,f"{node.full_name}\n{node.info['oid']}  ·  {node.kind}")
                if node.kind in ("table","row","column"):
                    levels={"table":0,"row":1,"column":2}[node.kind]
                    root=node.oid[:len(node.oid)-levels]
                    key=(node.module,root)
                    if key not in tables:
                        try:
                            catalog.table(root,node.module)
                        except ValueError:
                            tables[key]=False
                        else:
                            tables[key]=True
                    if tables[key]:
                        item.setIcon(1,table_icon)
                        item.setToolTip(1,t("action.open_table"))
                        item.setData(1,Qt.ItemDataRole.AccessibleTextRole,str(t("action.open_table")))
            return item
        try:
            if q:
                hits=[n for n in catalog.nodes if q in f"{n.full_name} {n.info['oid']} {n.info.get('description','')}".casefold()]
                for n in hits[:2000]:
                    make(self.tree,n.full_name,n)
                bind(self.count,"setText",t("status.matches",shown=min(2000,len(hits)),total=len(hits)))
                return
            if self.mode.currentIndex()==1:
                for module,nodes in sorted(catalog.modules.items()):
                    parent=make(self.tree,module)
                    for n in sorted(nodes,key=lambda n:n.oid):
                        make(parent,n.name,n)
            else:
                items={}
                def path(oid):
                    if not oid:
                        return self.tree
                    if oid not in items:
                        node=catalog.by_oid.get(oid)
                        text=node.name if node else { (1,):"iso", (1,3):"org", (1,3,6):"dod" }.get(oid,str(oid[-1]))
                        items[oid]=make(path(oid[:-1]),text,node)
                    return items[oid]
                for oid in sorted(catalog.by_oid):
                    path(oid)
                system=(1,3,6,1,2,1,1)
                for i in range(1,len(system)+1):
                    if system[:i] in items:
                        items[system[:i]].setExpanded(True)
                selected=items.get(system+(1,))
                if selected:
                    self.tree.setCurrentItem(selected)
                    self.tree.scrollToItem(selected)
            bind(self.count,"setText",t("status.modules",modules=len(catalog.modules),objects=len(catalog.nodes)))
        finally:
            self.tree.setUpdatesEnabled(True)

    def selection(self,item,previous):
        if item:
            node=item.data(0,Qt.ItemDataRole.UserRole)
            if node:
                self.session.inspect(node)

    def use(self,item,operation=None):
        node=item.data(0,Qt.ItemDataRole.UserRole)
        if not node:
            return
        oid=node.full_name
        if node.kind=="scalar" and operation not in ("WALK","BULK WALK","TABLE VIEW"):
            oid+=".0"
        self.session.oid.setText(oid)
        if operation:
            self.session.execute(operation)

    def click(self,item,column):
        if column==1 and not item.icon(1).isNull() and not self.session.task:
            self.use(item,"TABLE VIEW")

    def double_click(self,item,column):
        node=item.data(0,Qt.ItemDataRole.UserRole)
        if column!=0 or node is None:
            return
        access=(node.info.get("maxaccess") or "").lower().replace("-","")
        if access in ("notaccessible","accessiblefornotify","writeonly"):
            self.use(item)
        elif node.kind=="scalar" and not self.session.task:
            self.use(item,"GET")
        elif node.kind=="column" and not self.session.task:
            try:
                target=self.session.main.catalog.resolve(self.session.oid.text())
            except ValueError:
                target=()
            if target[:len(node.oid)]==node.oid and len(target)>len(node.oid):
                self.session.execute("GET")
            else:
                self.use(item)
        else:
            self.use(item)

    def context(self,pos):
        item=self.tree.itemAt(pos)
        if not item or not (node:=item.data(0,Qt.ItemDataRole.UserRole)):
            return
        menu=QMenu(self)
        for op in ("GET","GETNEXT","WALK","SET","TABLE VIEW"):
            action=menu.addAction(op,lambda checked=False,x=op:guarded(self,lambda:self.use(item,x))())
            if op=="TABLE VIEW":
                action.setEnabled(not item.icon(1).isNull())
        menu.addSeparator()
        instance=node.info["oid"] + (".0" if node.kind=="scalar" else "")
        menu.addAction(t("bookmarks.add"),lambda:self.session.bookmark(instance))
        menu.addAction(t("poll.open"),lambda:self.session.open_poll(instance))
        menu.addAction(tr('action.copy_oid'),lambda:QApplication.clipboard().setText(node.info["oid"]))
        menu.exec(self.tree.viewport().mapToGlobal(pos))


class Session(QWidget):
    def __init__(self,main,settings=None):
        super().__init__()
        s=settings or {}
        self.main=main
        self.tracker=None
        self.poll_settings=s.get("poll_settings",{})
        self.retired=False
        self.form=DeviceForm(Device(**s.get("device",{})),s.get("security_expanded"))
        self.oid=line(s.get("oid",SYS_DESCR),'hint.oid',mono=True)
        self.fit_oid_field()
        self.op=combo(OPS)
        self.non=spin(0,65535,s.get("non",0))
        self.rep=spin(0,512,s.get("rep",25))
        self.go=btn('action.execute',guarded(self,self.execute),"primary")
        self.halt=btn('action.stop',self.stop)
        self.halt.setEnabled(False)
        self.readback=btn("set.readback",guarded(self,self.read_back))
        self.form.write_settings.layout().addWidget(self.readback)
        self.readback.hide()
        self.nbox=field('label.non',self.non)
        self.rbox=field('label.rep',self.rep)
        self.opbox=field('label.op',self.op)
        command=wrapping_row((field('label.oid',self.oid),5),(self.opbox,2),self.nbox,self.rbox,row(self.go,self.halt))
        self.profiles=combo([])
        self.profiles.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.profiles.setMinimumContentsLength(19)
        self.profiles.activated.connect(self.choose_profile)
        self.form.version.currentTextChanged.connect(self.options)
        self.op.currentTextChanged.connect(self.options)
        self.op.setCurrentText(s.get("op","GET"))
        self.oid.returnPressed.connect(guarded(self,self.execute))
        self.details=QTextBrowser()
        self.details.setOpenLinks(False)
        self.details.anchorClicked.connect(self.inspect_link)
        self.log=QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setProperty("mono",True)
        self.log.setMaximumBlockCount(300)
        bind(self.log,"setPlaceholderText",t("hint.oplog"))
        self.log_lines=[]
        self.tree=MibTree(self)
        self.results=Grid(RESULT_COLS,self.result_value)
        self.results.widths(60,132,150,185,218,150,290,132,95,145,240)
        self.results.view.selectionModel().currentChanged.connect(self.result_selected)
        self.symbol=check("label.symbols")
        self.hex=check("label.hex")
        self.symbol.setChecked(s.get("symbol",False))
        self.hex.setChecked(s.get("hex",False))
        self.symbol.toggled.connect(self.repaint_results)
        self.hex.toggled.connect(self.repaint_results)
        self.filter=line(placeholder='hint.filter')
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.results.proxy.setFilterFixedString)
        self.counter=label("","hint")
        bind(self.counter,"setText",t("status.rows",count=0))
        self.tools_button=btn("tools.oid")
        self.tools_menu=QMenu(self.tools_button)
        self.tools_menu.aboutToShow.connect(self.build_tools)
        self.tools_button.setMenu(self.tools_menu)
        self.results.context_actions=self.result_actions
        result_pane=column(wrapping_row((label('label.results',"section"),1),self.counter,self.tools_button,
                               btn('action.export',self.results.export),btn('action.clear',self.clear)),
                           wrapping_row((self.filter,1),self.symbol,self.hex),(self.results,1))
        self.horizontal=QSplitter(Qt.Orientation.Horizontal)
        self.horizontal.addWidget(self.tree)
        self.horizontal.addWidget(result_pane)
        self.horizontal.setStretchFactor(1,1)
        self.lower=QSplitter(Qt.Orientation.Horizontal)
        self.lower.addWidget(column(label('label.details',"section"),(self.details,1)))
        self.lower.addWidget(column(label('label.log',"section"),(self.log,1)))
        self.vertical=QSplitter(Qt.Orientation.Vertical)
        self.vertical.addWidget(self.horizontal)
        self.vertical.addWidget(self.lower)
        self.vertical.setStretchFactor(0,1)
        self.table=Grid(["Index"])
        self.table_headers=dict(s.get("table_headers",{}))
        self.table_schema=""
        self.table_title=label('label.snmp_table',"section")
        self.table_count=label("","hint")
        self.table_count.setWordWrap(True)
        self.auto=check("label.auto")
        self.interval=spin(1,86400,s.get("interval",10))
        bind(self.interval,"setSuffix",t("unit.seconds"))
        self.refresh=QTimer(self)
        self.refresh.timeout.connect(self.poll)
        self.auto.toggled.connect(self.auto_changed)
        self.interval.valueChanged.connect(self.auto_changed)
        self.table_oid=s.get("table_oid",TABLE_DEFAULT)
        self.browser_oid=self.oid.text()
        self.table_page=column(wrapping_row((self.table_title,1),self.table_count,self.auto,self.interval,
                                   btn('action.refresh',guarded(self,lambda:self.execute("TABLE VIEW"))),btn('action.export',self.table.export)),
                               (self.table,1))
        self.views=QStackedWidget()
        self.views.addWidget(self.vertical)
        self.views.addWidget(self.table_page)
        lay=QVBoxLayout(self)
        lay.setContentsMargins(0,0,0,0)
        lay.setSpacing(10)
        lay.addWidget(card(column(self.form,command)))
        lay.addWidget(self.views,1)
        self.status=label('status.ready',"hint")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.client=None
        self.task=None
        self.table_data={}
        self.run_count=0
        self.row_number=0
        self.serial=0
        self.set_values=s.get("bindings",[])
        self.clock=QTimer(self,interval=250)
        self.clock.timeout.connect(self.progress)
        self.options()
        self.tree.rebuild()
        self.update_table_hint()
        restore_split(self.horizontal,s,"horizontal",[310,1040])
        restore_split(self.lower,s,"lower",[685,660])
        restore_split(self.vertical,s,"vertical",[425,180])
        if s.get("columns"):
            self.results.restore_header(s["columns"])
        result_header=self.results.view.horizontalHeader()
        if not s.get("result_order_initialized") and all(result_header.logicalIndex(i)==i for i in range(result_header.count())):
            for position,name in enumerate(("Name","OID","Value")):
                result_header.moveSection(result_header.visualIndex(RESULT_COLS.index(name)),position)
        self.apply_result_columns()
        self.refresh_profiles()

    def apply_result_columns(self):
        hidden=self.main.state.get("hidden_result_columns",[])
        for name in OPTIONAL_RESULT_COLS:
            self.results.view.setColumnHidden(RESULT_COLS.index(name),name in hidden)
        if self.table_schema:
            count=len(self.table.model.columns)
            for offset,name in enumerate(("Complete","Reason"),count-2):
                self.table.view.setColumnHidden(offset,name in hidden)

    def fit_oid_field(self):
        metrics=self.oid.fontMetrics()
        self.oid.setMinimumWidth(metrics.horizontalAdvance(SYS_DESCR)+metrics.height()+12)

    def update_table_hint(self):
        if not self.table_schema:
            if self.main.catalog.modules:
                bind(self.table_count,"setText","")
            else:
                bind(self.table_count,"setText",t("hint.table_requires_mib"))

    def bookmark(self, value=None):
        oid=dotted(self.main.catalog.resolve(value or self.oid.text()))
        old=self.main.bookmarks.get(oid) or self.main.catalog.label(self.main.catalog.resolve(oid)) or oid
        name,ok=QInputDialog.getText(self,t("bookmarks.title"),t("bookmarks.name"),text=old)
        if ok and name.strip():
            self.main.bookmarks[oid]=name.strip()
            self.main.save()
            self.main.statusBar().showMessage(t("bookmarks.saved",oid=oid),3500)

    def use_bookmark(self, oid):
        self.oid.setText(oid)
        self.oid.setFocus()

    def forget_bookmark(self, oid):
        self.main.bookmarks.pop(oid,None)
        self.main.save()

    def build_tools(self):
        menu=self.tools_menu
        menu.clear()
        bookmarks=menu.addMenu(t("bookmarks.title"))
        bookmarks.addAction(t("bookmarks.add"),guarded(self,self.bookmark))
        try:
            oid=dotted(self.main.catalog.resolve(self.oid.text()))
        except ValueError:
            oid=None
        if oid in self.main.bookmarks:
            bookmarks.addAction(t("bookmarks.remove"),lambda:self.forget_bookmark(oid))
        bookmarks.addSeparator()
        for value,name in sorted(self.main.bookmarks.items(),key=lambda item:item[1].casefold()):
            caption=name if name==value else f"{name}   ·   {value}"
            action=bookmarks.addAction(caption)
            action.triggered.connect(lambda checked=False,x=value:self.use_bookmark(x))
        if not self.main.bookmarks:
            bookmarks.addAction(t("bookmarks.empty")).setEnabled(False)
        menu.addAction(t("poll.open")+"\tF8",lambda:self.open_poll(self.oid.text()))
        menu.addAction(t("diff.open_dialog"),self.main.open_comparison)

    def result_actions(self, menu, record):
        if record:
            oid=record["OID"]
            menu.addAction(t("bookmarks.add"),lambda:self.bookmark(oid))
            menu.addAction(t("poll.open"),lambda:self.open_poll(oid))

    def open_poll(self, oid):
        if self.tracker is None:
            self.tracker=PollDialog(self)
        self.tracker.prepare(oid)
        return self.tracker

    def refresh_profiles(self):
        self.profiles.clear()
        self.profiles.addItem(tr('choice.profile'),None)
        for item in sorted(self.main.profiles,key=lambda p:(not p.get("favorite"),p["name"].casefold())):
            self.profiles.addItem(("★ " if item.get("favorite") else "")+item["name"],item)

    def choose_profile(self,index):
        item=self.profiles.itemData(index)
        if item:
            self.form.set_device(Device(**item["device"]))
            self.main.rename_session(self,item["name"])

    def options(self):
        v1=self.form.version.currentText()=="v1"
        for key in ("GETBULK","BULK WALK"):
            self.op.model().item(self.op.findText(key)).setEnabled(not v1)
        if v1 and self.op.currentText() in ("GETBULK","BULK WALK"):
            self.op.setCurrentText("WALK")
        op=self.op.currentText()
        self.nbox.setVisible(op=="GETBULK")
        self.rbox.setVisible(op in ("GETBULK","BULK WALK","TABLE VIEW") and not v1)
        self.form.write_settings.setVisible(op=="SET")
        self.readback.setVisible(op=="SET")
        self.rep.setMinimum(0 if op=="GETBULK" else 1)

    def switch_view(self,table):
        if bool(self.views.currentIndex()) == table:
            return
        if table:
            self.browser_oid=self.oid.text()
            self.oid.setText(self.table_oid)
            self.previous_op=self.op.currentText()
            self.op.setCurrentText("TABLE VIEW")
        else:
            self.table_oid=self.oid.text()
            self.oid.setText(self.browser_oid)
            self.op.setCurrentText(getattr(self,"previous_op","GET"))
            if self.op.currentText()=="TABLE VIEW":
                self.op.setCurrentText("GET")
        self.views.setCurrentIndex(int(table))
        self.op.setEnabled(not table)

    def inspect(self,node):
        info=node.info
        syntax=info.get("syntax",{}).get("type","")
        kind_key="type."+node.kind
        kind=t(kind_key) if kind_key in CATALOGS["en"] else node.kind
        indices=", ".join(("IMPLIED " if i.get("implied") else "")+i["object"] for i in info.get("indices",[]))
        aug=info.get("augmention",{})
        items={"OID":info["oid"],"Module":node.module,"Kind":kind,"Syntax":syntax,"Access":info.get("maxaccess"),
               "Status":info.get("status"),"Units":info.get("units"),"Index":indices,"Augments":aug.get("object")}
        _,constraints=self.main.catalog.syntax(node)
        items["Enumerations"]=", ".join(f"{k}({v})" for k,v in constraints.get("enumeration",{}).items())
        items["Constraints"]="; ".join(f"{k.upper()} " + " | ".join(
            f"{r['min']}..{r['max']}" if isinstance(r,dict) and "min" in r else str(r) for r in ranges)
            for k,ranges in constraints.items() if isinstance(ranges,list))
        items["Objects"]=", ".join(obj.get("object","") for obj in info.get("objects",[]) if isinstance(obj,dict))
        items["DISPLAY-HINT"]=self.main.catalog.effective_hint(node)
        items["DEFVAL"]=json.dumps(info.get("default"),ensure_ascii=False) if "default" in info else ""
        items["Status"]=str(items["Status"] or "")+(" — "+str(t("mib.invalid_model")) if node.full_name in self.main.catalog.invalid_objects else "")
        details=" &nbsp; · &nbsp; ".join(f"<b>{escape(header(k))}</b> &nbsp;{escape(str(v))}" for k,v in items.items() if v)
        conformance={k:info[k] for k in ("supports","compliance") if k in info}
        extra=("<p><b>"+escape(t("mib.conformance"))+"</b></p><pre>"+
            escape(json.dumps(conformance,ensure_ascii=False,indent=2))+"</pre>") if conformance else ""
        extra+="<p>"+" · ".join(f'<a href="mib:{escape(name)}">{escape(name)}</a>' for name in info.get("conformance_links",[]))+"</p>"
        warning=self.main.catalog.presentation_issues.get(node.full_name)
        if warning:extra+="<p>"+escape(render(warning))+"</p>"
        self.details.setHtml(f"<b>{escape(node.full_name)}</b><p>{escape(info.get('description',''))}</p><p>{details}</p>{extra}")

    def inspect_link(self,url):
        name=url.toString().removeprefix("mib:")
        if node:=self.main.catalog.by_name.get(name):self.inspect(node)

    def result_selected(self,current,previous):
        r=self.results.current()
        if r and (node:=self.main.catalog.lookup(r["_bind"].oid,r.get("_module"))):
            self.inspect(node)

    def add_log(self,message):
        stamp=now()[11:23]
        self.log_lines=[*self.log_lines[-299:],(stamp,message)]
        self.log.appendPlainText(f"{stamp}  {render(message)}")

    def result_value(self,r,k):
        if k=="Type" and r["_bind"].raw is not None:
            node=self.main.catalog.lookup(r["_bind"].oid,r.get("_module"))
            if node and self.main.catalog.syntax(node)[0].lower()=="bits":
                return "BITS"
        if k=="Response Time":
            return t("unit.ms",ms=r["_sort"][k])
        if k=="Value":
            catalog=self.main.catalog
            value=catalog.present(r["_bind"],self.hex.isChecked(),r.get("_module"))
            node=catalog.lookup(r["_bind"].oid,r.get("_module"))
            if node and node.full_name in catalog.presentation_issues:
                r.setdefault("_tips",{})["Value"]=render(catalog.presentation_issues[node.full_name])
            return value
        if k=="OID" and self.symbol.isChecked():
            return r["Name"] or r["OID"]
        return r.get(k,"")

    def repaint_results(self):
        m=self.results.model
        if m.rows:
            m.dataChanged.emit(m.index(0,0),m.index(len(m.rows)-1,len(m.columns)-1))
        self.results.view.viewport().update()

    def clear(self):
        self.row_number=0
        self.results.model.replace([])
        bind(self.counter,"setText",t("status.rows",count=0))

    def progress(self):
        bind(self.status,"setText",t("status.progress",operation=self.active_op,count=self.run_count,seconds=time.monotonic()-self.started))

    def auto_changed(self):
        if self.auto.isChecked():
            self.refresh.start(self.interval.value()*1000)
        else:
            self.refresh.stop()

    def poll(self):
        if not self.task and self.views.currentIndex()==1:
            try:
                self.execute("TABLE VIEW")
            except ValueError as exc:
                self.auto.setChecked(False)
                bind(self.status,"setText",explain(exc))

    def execute(self,forced=None):
        if self.task:
            return
        op=forced or self.op.currentText()
        target=self.oid.text().strip()
        if op=="TABLE VIEW" and self.views.currentIndex()!=1:
            self.table_oid=target
            self.main.navigate(1)
            self.oid.setText(target)
        self.op.setCurrentText(op)
        device=self.form.validated_device()
        cat=self.main.catalog
        roots=[cat.resolve(part) for part in target.split(",")]
        self.query_modules=[(root,part.strip().split("::",1)[0] if "::" in part else None)
            for root,part in zip(roots,target.split(","))]
        values=[]
        if op=="SET":
            source=self.set_values if self.set_values and self.set_values[0][0]==target else [(target,"OCTET STRING","")]
            edited=edit_bindings(self,source)
            if edited is None:
                return
            self.set_values=edited
            values=[(cat.resolve(oid),typ,val) for oid,typ,val in edited]
            self.query_modules=[(root,str(text).split("::",1)[0] if "::" in str(text) else None)
                for root,(text,_,_) in zip([v[0] for v in values],edited)]
            if not values:
                raise ValueError(t('error.bind'))
            self.oid.setText(edited[0][0])
            target=edited[0][0]
        if op=="TABLE VIEW":
            node,self.entry,self.columns=cat.table(roots[0],self.query_modules[0][1])
            roots=[node.oid]
            self.table_oid=target
            self.table_title.setText(node.full_name)
            self.table_data={}
            self.column_map={n.oid:n for n in self.columns}
            names=[n.name for n in self.columns]
            schema=node.full_name+"|"+"|".join(names)
            if schema!=self.table_schema:
                self.save_table_header()
                self.table_schema=schema
                self.table.model.literal_columns=set(names)
                self.table.model.replace([],["Index",*names,"Complete","Reason"])
                self.table.widths(190,*[150 for _ in names],145,240)
                if saved:=self.table_headers.get(schema):
                    self.table.restore_header(saved)
                self.apply_result_columns()
        if self.client and self.client.device!=device:
            self.main.bridge.loop.call_soon_threadsafe(self.client.close)
            self.client=None
        if not self.client:
            self.client=Client(device,lambda f:self.main.trace_from_worker(f,"Request"),lambda:self.main.capture)
        self.active_op,self.started,self.run_count=op,time.monotonic(),0
        self.serial+=1
        serial=self.serial
        self.go.setEnabled(False)
        self.halt.setEnabled(True)
        self.clock.start()
        self.progress()
        self.add_log(f"{op}  {device.host}:{device.port}  {target}")
        self.main.remember(device)
        request={"device":asdict(device),"oid":target,"operation":op,"timestamp":now(),
                 "values":self.set_values if op=="SET" else [],"non":self.non.value(),"rep":self.rep.value()}
        client=self.client
        capture=op in ("GET","WALK","BULK WALK")
        async def perform():
            collected=[] if capture else None
            size=0
            def deliver(page,ms):
                nonlocal collected,size
                if collected is not None:
                    size+=sum(128+8*len(b.oid)+4*len(b.value)+len(b.raw or b"") for b in page)
                    if len(collected)+len(page)<=SNAPSHOT_LIMIT and size<=SNAPSHOT_BYTES:
                        collected.extend(page)
                    else:
                        collected=None
                self.main.bridge.post(self.receive_page,serial,op,device,page,ms)
            problem=""
            try:
                result=await client.execute(op,roots,deliver,values,request["non"],request["rep"],
                    self.main.state.get("walk_limit",100000),self.main.state.get("walk_seconds",900))
            except (RequestError,asyncio.CancelledError) as exc:
                if op not in ("WALK","BULK WALK","TABLE VIEW"):
                    raise
                result=getattr(exc,"result",OperationResult(len(collected or []),False,
                    "cancelled" if isinstance(exc,asyncio.CancelledError) else "error"))
                problem=t("status.stopped") if isinstance(exc,asyncio.CancelledError) else explain(exc)
            snapshot=Snapshot.capture(device,op,roots,collected,request["timestamp"],result.complete,result.reason) if collected is not None else None
            return snapshot,problem,result
        def finish(value,error):
            snapshot=None
            result=None
            if value is not None:
                snapshot,problem,result=value
                error=problem or error
            self.task=None
            if self.retired or self.main.closing:
                return
            self.go.setEnabled(True)
            self.halt.setEnabled(False)
            self.clock.stop()
            if error and self.auto.isChecked():
                self.auto.setChecked(False)
            ms=(time.monotonic()-self.started)*1000
            status=error or t("status.completed")
            if op=="SET" and error and client.last_outcome=="not_sent":
                status=t("set.not_sent",detail=error)
            summary=t("status.finish",status=status,count=self.run_count,seconds=ms/1000)
            bind(self.status,"setText",summary)
            self.add_log(summary)
            complete=bool(result is not None and result.complete)
            reason=result.reason if result is not None else "error"
            for row_record in self.results.model.rows:
                if row_record.get("_serial")==serial:
                    row_record.update(Complete=t("walk.complete" if complete else "walk.partial"),Reason=t("walk.reason."+reason))
            self.repaint_results()
            if op=="TABLE VIEW":
                for row_record in self.table_data.values():
                    row_record.update(Complete=t("walk.complete" if complete else "walk.partial"),Reason=t("walk.reason."+reason))
                self.table.model.replace([self.table_data[index] for index in sorted(self.table_data)])
                bind(self.table_count,"setText",t("status.entries",count=len(self.table_data)))
            if snapshot is not None:
                self.main.add_capture(snapshot)
            elif capture and not error:
                self.add_log(t("diff.skipped"))
            self.main.record({**request,"status":pack(status),"count":self.run_count,"elapsed":round(ms,2),
                "complete":complete,"reason":reason,
                "retained":len(self.table_data) if op=="TABLE VIEW" else sum(r.get("_serial")==serial for r in self.results.model.rows),
                "outcome":client.last_outcome if op=="SET" else "","attempts":client.monitor.set_attempts if op=="SET" else 0})
        self.task=self.main.bridge.submit(perform(),finish)

    def read_back(self):
        if self.task:
            return
        if self.set_values:
            self.oid.setText(",".join(str(item[0]) for item in self.set_values))
        self.execute("GET")
        self.add_log(t("set.readback_note"))

    def receive_page(self,serial,op,device,page,ms):
        if self.retired or self.main.closing or serial!=self.serial:
            return
        stamp=now()[11:23]
        cat=self.main.catalog
        if op=="TABLE VIEW":
            for b in page:
                node=cat.lookup(b.oid,self.entry.module)
                if node is None or node.oid not in self.column_map:
                    continue
                suffix=b.oid[len(node.oid):]
                if suffix not in self.table_data:
                    self.table_data[suffix]={"Index":cat.index_label(self.entry,suffix),"_tips":{"Index":dotted(suffix)},"_sort":{"Index":suffix}}
                r=self.table_data[suffix]
                r[node.name]=cat.present(b,module=self.entry.module)
                r["_tips"][node.name]=dotted(b.oid)
                if b.number is not None:
                    r["_sort"][node.name]=b.number
        else:
            records=[]
            for position,b in enumerate(page):
                self.row_number+=1
                query_index=position
                if op=="GETBULK":
                    n=min(self.non.value(),len(self.query_modules));r=len(self.query_modules)-n
                    query_index=position if position<n else n+(position-n)%r if r else -1
                if op in ("WALK","BULK WALK"):query_index=0
                module=self.query_modules[query_index][1] if 0<=query_index<len(self.query_modules) else None
                records.append({"Number":self.row_number,"Timestamp":stamp,"Device":f"{device.host}:{device.port}",
                    "OID":dotted(b.oid),"Name":cat.label(b.oid,module),"Type":b.type,
                    "Complete":t("walk.partial"),"Reason":"","_serial":serial,"_module":module,
                    "Response Time":f"{ms:.1f} ms","Status":b.type if b.type in ("NoSuchObject","NoSuchInstance","EndOfMibView") else "OK",
                    "_bind":b,"_sort":{"OID":b.oid,"Response Time":ms,"Value":b.number if b.number is not None else b.value}})
            self.results.model.append(records,100000)
            bind(self.counter,"setText",t("status.rows",count=len(self.results.model.rows)))
        self.run_count+=len(page)

    def stop(self):
        self.auto.setChecked(False)
        if self.task:
            self.task.cancel()

    def save_table_header(self):
        if self.table_schema:
            self.table_headers[self.table_schema]=self.table.save_header()

    def snapshot(self):
        self.save_table_header()
        return {"poll_settings":self.tracker.settings() if self.tracker else self.poll_settings,
                "table_headers":self.table_headers,"device":asdict(self.form.device()),"oid":self.browser_oid if self.views.currentIndex() else self.oid.text(),
                "op":self.op.currentText() if not self.views.currentIndex() else getattr(self,"previous_op","GET"),
                "rep":self.rep.value(),"non":self.non.value(),"symbol":self.symbol.isChecked(),"hex":self.hex.isChecked(),
                "table_oid":self.oid.text() if self.views.currentIndex() else self.table_oid,"interval":self.interval.value(),
                "horizontal":state_of(self.horizontal),"lower":state_of(self.lower),"vertical":state_of(self.vertical),
                "columns":self.results.save_header(),"result_order_initialized":True,"bindings":self.set_values,
                "security_expanded":self.form.security_toggle.isChecked()}

