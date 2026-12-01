"""Batch management of active modules and the managed offline library."""
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QListWidget, QMessageBox, QPlainTextEdit,
    QPushButton, QMenu, QSplitter, QTabWidget, QVBoxLayout,QInputDialog,
)

from .browser import restore_split, state_of
from .i18n import bind, render, t
from .mibs import Catalog
from .widgets import Grid, SortProxy, btn, check, column, combo, guarded, label, line, row, scrolled


STATES=("all","manual","automatic","loaded","available","unloaded","error","missing","warning","retained")


class ModuleFilter(SortProxy):
    def __init__(self):
        super().__init__()
        self.query=""
        self.state="all"

    def filterAcceptsRow(self, source_row, parent):
        record=self.sourceModel().rows[source_row]
        return (self.state=="all" or self.state==record["_state"]) and self.query in (
            record["Module"]+" "+record["File"]).casefold()


class MibManager(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.main=main
        bind(self,"setWindowTitle",t("dialog.mibs"))
        self.setAcceptDrops(True)
        self.grid=Grid(("Module","State","File","Revision","Objects","Source"))
        old=self.grid.proxy
        self.grid.proxy=ModuleFilter()
        self.grid.proxy.setSourceModel(self.grid.model)
        self.grid.view.setModel(self.grid.proxy)
        old.deleteLater()
        self.grid.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.grid.widths(265,245,235,165,100,340)
        self.grid.view.selectionModel().selectionChanged.connect(self.selected_changed)
        self.grid.view.selectionModel().currentChanged.connect(lambda *_:self.details())
        self.search=line(placeholder="mib.find")
        bind(self.search,"setAccessibleName",t("mib.find"))
        self.filter=combo(tuple("mib.state."+s for s in STATES))
        self.search.textChanged.connect(self.filter_rows)
        self.filter.currentIndexChanged.connect(self.filter_rows)
        self.recursive=check("label.recursive")
        self.recursive.setChecked(True)
        self.base=check("mib.base")
        bind(self.base,"setToolTip",t("mib.base_tip"))
        self.base.setChecked(main.standard_mibs)
        self.base.toggled.connect(self.toggle_base)
        self.validation=combo(("mib.mode.strict","mib.mode.compatibility"))
        self.validation.setCurrentIndex(int(main.library.state["validation"]=="compatibility"))
        self.validation.activated.connect(self.change_validation)
        from .widgets import field
        validation_row=row(field("mib.validation",self.validation),None,
                           btn("mib.resolve",guarded(self,self.resolve_conflicts)))
        self.progress=label("status.ready","hint")
        self.progress.setWordWrap(True)
        self.selected_count=label("","hint")
        self.log=QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setProperty("mono",True)
        self.detail=QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setProperty("mono",True)
        self.tabs=QTabWidget()
        self.tabs.addTab(self.detail,t("mib.details"))
        self.tabs.addTab(self.log,t("label.diagnostics"))
        self.split=QSplitter(Qt.Orientation.Vertical)
        self.split.addWidget(self.grid)
        self.split.addWidget(self.tabs)
        self.import_files=btn("action.import_files",self.pick_files,"primary")
        self.import_folder=btn("action.import_folder",self.pick_folder)
        self.reload=btn("mib.rescan",self.rescan)
        self.stop=btn("action.stop",lambda:main.mib_cancel.set())
        self.load=btn("mib.load_selected",lambda:self.toggle(True))
        self.unload=btn("mib.unload_selected",lambda:self.toggle(False))
        self.remove=btn("mib.remove_selected",self.forget)
        bind(self.load,"setToolTip",t("mib.load_tip"))
        bind(self.unload,"setToolTip",t("mib.unload_tip"))
        bind(self.remove,"setToolTip",t("mib.remove_tip"))
        self.actions=btn("mib.actions")
        menu=QMenu(self.actions)
        menu.aboutToShow.connect(self.build_actions)
        self.actions.setMenu(menu)
        self.action_menu=menu
        content=column(row(self.import_files,self.import_folder,self.recursive,None,self.reload,self.stop),validation_row,
                       row((self.search,2),(self.filter,1)),(self.split,1),self.progress,
                       row(self.base,None,self.selected_count))
        layout=QVBoxLayout(self)
        layout.addWidget(scrolled(content),1)
        layout.addWidget(row(self.load,self.unload,self.remove,None))
        layout.addWidget(row(self.actions,None,btn("action.close",self.accept)))
        self.resize(1180,650)
        restore_split(self.split,main.state,"mib_split",[420,155])
        if saved:=main.state.get("mib_header"):
            from PySide6.QtCore import QByteArray
            self.grid.view.horizontalHeader().restoreState(QByteArray.fromBase64(saved.encode()))
        self.grid.fit_headers()
        self.refresh()
        self.busy(bool(main.mib_job))

    def selected(self):
        return {self.grid.model.rows[self.grid.proxy.mapToSource(index).row()]["Module"]
                for index in self.grid.view.selectionModel().selectedRows()}

    def selected_changed(self, *_):
        bind(self.selected_count,"setText",t("mib.selected",count=len(self.selected()),total=self.grid.proxy.rowCount()))

    def filter_rows(self, *_):
        self.grid.proxy.beginFilterChange()
        self.grid.proxy.query=self.search.text().strip().casefold()
        self.grid.proxy.state=STATES[self.filter.currentIndex()]
        self.grid.proxy.endFilterChange()
        self.selected_changed()

    def refresh(self):
        library=self.main.library
        self.validation.setCurrentIndex(int(library.state["validation"]=="compatibility"))
        doc=library.doc or self.main.catalog.doc
        active=self.main.catalog.modules
        manual=set(library.state["roots"])
        excluded=set(library.state["excluded"])
        rows=[]
        for name,record in sorted(library.selected.items()):
            issues=library.issues.get(name,doc.get("issues",{}).get(name,[]))
            failures={i["kind"] for i in issues}-{"conflict","retained"}
            if record.error:
                failures.add("syntax")
            if name in active:
                state="manual" if name in manual else "loaded" if record.origin=="builtin" and self.main.standard_mibs else "automatic"
                if failures:state="warning"
                if any(i["kind"]=="retained" for i in issues):state="retained"
            elif failures:
                state="missing" if failures&{"missing","dependency","symbol","revision"} else "error"
            else:
                state="unloaded" if name in excluded else "available"
            rows.append({"Module":name,"State":t("mib.state."+state),"File":Path(record.original).name,
                         "Revision":record.revision,"Objects":len(active.get(name,[])),"Source":record.original,
                         "_state":state,"_sort":{"Objects":len(active.get(name,[]))}})
        chosen=self.selected()
        current=self.grid.current()
        current_name=current["Module"] if current else None
        self.grid.model.replace(rows)
        for i in range(self.grid.proxy.rowCount()):
            if self.grid.proxy.index(i,0).data() in chosen:
                from PySide6.QtCore import QItemSelectionModel
                self.grid.view.selectionModel().select(self.grid.proxy.index(i,0),QItemSelectionModel.SelectionFlag.Select|QItemSelectionModel.SelectionFlag.Rows)
                if self.grid.proxy.index(i,0).data()==current_name:
                    self.grid.view.selectionModel().setCurrentIndex(self.grid.proxy.index(i,0),QItemSelectionModel.SelectionFlag.NoUpdate)
        self.log.setPlainText("\n\n".join([*(render(library.problem_text(i)) for issues in doc.get("issues",{}).values() for i in issues),
            *map(render,self.main.catalog.doc.get("catalog_problem_texts",[]))]) or t("status.resolved"))
        with QSignalBlocker(self.base):
            self.base.setChecked(self.main.standard_mibs)
        self.tabs.setTabText(0,t("mib.details"))
        self.tabs.setTabText(1,t("label.diagnostics"))
        self.details()
        self.selected_changed()

    def details(self):
        record=self.grid.current()
        if record is None:
            self.detail.clear()
            return
        library=self.main.library
        module=library.selected.get(record["Module"])
        if module is None:
            return
        dependents=library.dependents({module.name},False)
        lines=[t("mib.detail",module=module.name,file=Path(module.original).name,path=module.original,
                 managed=module.path,source=t("mib.builtin" if module.origin=="builtin" else "mib.user"),revision=module.revision or "—",
                 imports="\n".join(f"{n}   {', '.join(s)}" for n,s in module.imports.items()) or "—",
                 dependents=", ".join(sorted(dependents)) or "—")]
        for issue in library.doc.get("issues",{}).get(module.name,[]):
            lines.extend([library.problem_text(issue),t("mib.searched",paths="\n".join(issue["searched"]))])
        if module.error:
            lines.append(t("mib.reason.syntax")+"\n"+module.error)
        versions=library.records.get(module.name,[])
        if len(versions)>1:
            lines.append(t("mib.versions"))
            lines.extend(f"{r.revision or '—'}   {r.original}   SHA-256 {r.digest}" for r in versions)
        self.detail.setPlainText("\n\n".join(map(render,lines)))

    def busy(self, value):
        self.validation.setEnabled(not value)
        for w in (self.import_files,self.import_folder,self.reload,self.load,self.unload,self.remove,self.actions,self.base):
            w.setEnabled(not value)
        self.stop.setEnabled(value)
        if not value:
            bind(self.progress,"setText",t("status.ready"))

    def change_validation(self,index):
        if not self.main.set_mib_validation(("strict","compatibility")[index]):self.refresh()

    def resolve_conflicts(self):
        from .domain import dotted
        from copy import deepcopy
        catalog=self.main.catalog
        if not catalog.unresolved:
            QMessageBox.information(self,t("mib.resolve"),t("mib.provider_none"))
            return
        for oid,nodes in list(catalog.unresolved.items()):
            if not nodes:continue
            choices=[n.full_name for n in nodes]
            name,ok=QInputDialog.getItem(self,t("mib.resolve"),t("mib.provider",oid=dotted(oid)),choices,0,False)
            if not ok:break
            catalog.choose_provider(oid,name)
        self.main.library.state["providers"]=deepcopy(catalog.doc.get("providers",{}))
        self.main.apply_catalog_filters()

    def build_actions(self):
        menu=self.action_menu
        menu.clear()
        menu.addAction(t("mib.select_all"),self.grid.view.selectAll)
        menu.addAction(t("mib.unload_all"),lambda:self.batch("unload",set(self.main.catalog.modules)))
        menu.addAction(t("mib.delete_all"),lambda:self.batch("remove",set(self.main.library.selected)))
        menu.addAction(t("mib.unload_users"),lambda:self.batch("unload",{n for n,r in self.main.library.selected.items() if r.origin!="builtin"}))
        menu.addSeparator()
        menu.addAction(t("mib.search_dirs"),self.directories)
        menu.addAction(t("mib.retry"),lambda:self.main.load_mibs([]))

    def confirm(self, operation, names, dependents):
        message=QMessageBox(self)
        message.setIcon(QMessageBox.Icon.Warning if dependents else QMessageBox.Icon.Question)
        message.setWindowTitle(t("mib.confirm."+operation))
        message.setText(t("mib.confirm_group",count=len(names),dependent=len(dependents)))
        message.setInformativeText(t("mib.with_dependents" if dependents else "mib.confirm_remove"))
        message.setDetailedText("\n".join(sorted(names))+ ("\n\n"+t("mib.dependents")+"\n"+"\n".join(sorted(dependents)) if dependents else ""))
        yes=message.addButton(t("mib.confirm_proceed"),QMessageBox.ButtonRole.AcceptRole)
        cancel=message.addButton(t("action.cancel"),QMessageBox.ButtonRole.RejectRole)
        message.setDefaultButton(cancel)
        for button in message.findChildren(QPushButton):
            button.setMinimumWidth(button.fontMetrics().horizontalAdvance(button.text())+32)
        message.setMinimumWidth(sum(button.minimumWidth() for button in message.findChildren(QPushButton))+80)
        message.exec()
        return message.clickedButton() is yes

    def batch(self, operation, names=None):
        if self.main.mib_job:
            return False
        names=set(names if names is not None else self.selected())
        if not names:
            return False
        library=self.main.library
        dependents=library.dependents(names)
        if (dependents or operation=="remove") and not self.confirm(operation,names,dependents):
            return False
        names.update(dependents)
        if operation=="remove":
            self.main.remove_mib_modules(names,self.batch_finished)
            return True
        succeeded,failed=library.unload(names),{}
        self.main.excluded=set(library.state["excluded"])
        self.main.sources={original:cached for cached,original in library.state["files"].items()}
        self.main.catalog=Catalog(library.doc)
        self.main.catalog_changed()
        self.main.save()
        self.batch_finished(succeeded,failed)
        return True

    def batch_finished(self,succeeded,failed):
        self.busy(False)
        bind(self.progress,"setText",t("mib.batch_result",count=len(succeeded),errors=len(failed)))
        lines=[t("mib.processed",modules=", ".join(succeeded) or "—")]
        lines.extend(f"{n} — {why}" for n,why in failed.items())
        self.log.setPlainText("\n\n".join(lines))
        if failed:
            self.tabs.setCurrentWidget(self.log)

    def toggle(self, load):
        names=self.selected()
        if load and names:
            self.main.load_mibs([],load_names=names)
        elif not load:
            self.batch("unload",names)

    def forget(self):
        self.batch("remove")

    def toggle_base(self, checked):
        if not checked:
            names=set(self.main.catalog.modules)&set(self.main.catalog.doc["base"])
            if names and not self.batch("unload",names):
                with QSignalBlocker(self.base):
                    self.base.setChecked(True)
                return
        else:
            base=set(Catalog.standard().doc["base"])
            self.main.library.state["hidden"]=[]
            self.main.library.state["removed"]=sorted(set(self.main.library.state.get("removed",[]))-base)
            self.main.library.state["excluded"]=sorted(set(self.main.library.state["excluded"])-base)
        self.main.standard_mibs=checked
        self.main.load_mibs([])

    def rescan(self):
        self.main.load_mibs([],rescan=True)

    def directories(self):
        dialog=QDialog(self)
        bind(dialog,"setWindowTitle",t("mib.search_dirs"))
        listing=QListWidget()
        listing.addItems(self.main.library.state["search"])
        def add():
            path=QFileDialog.getExistingDirectory(dialog,t("mib.search_dirs"))
            if path and path not in [listing.item(i).text() for i in range(listing.count())]:
                listing.addItem(path)
        def remove():
            listing.takeItem(listing.currentRow())
        layout=QVBoxLayout(dialog)
        caption=label("mib.recursive_search")
        caption.setWordWrap(True)
        layout.addWidget(caption)
        layout.addWidget(listing)
        layout.addWidget(row(btn("mib.add_directory",add),btn("mib.remove_directory",remove),None,
                             btn("action.cancel",dialog.reject),btn("action.save",dialog.accept)))
        dialog.resize(760,420)
        if dialog.exec()==QDialog.DialogCode.Accepted:
            self.main.library.state["search"]=[listing.item(i).text() for i in range(listing.count())]
            self.main.load_mibs([])

    def pick_files(self):
        paths,_=QFileDialog.getOpenFileNames(self,t("dialog.mib_files"),"",t("dialog.all_files"))
        if paths:
            self.main.load_mibs(paths)

    def pick_folder(self):
        path=QFileDialog.getExistingDirectory(self,t("dialog.mib_folder"))
        if path:
            self.main.load_mibs([path],self.recursive.isChecked())

    def dragEnterEvent(self,event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self,event):
        self.main.load_mibs([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()],self.recursive.isChecked())
        event.acceptProposedAction()

    def done(self,result):
        self.main.state["mib_split"]=state_of(self.split)
        self.main.state["mib_header"]=state_of(self.grid.view.horizontalHeader())
        super().done(result)
