"""Shared Qt controls, virtual data grids and tabular export."""
import csv
import io
import json
from pathlib import Path

from PySide6.QtCore import Qt, QByteArray, QAbstractTableModel, QModelIndex, QSortFilterProxyModel
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
    QMessageBox, QPushButton, QScrollArea, QSpinBox, QTableView, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget
)
from .i18n import t, bind, header, render, explain, CATALOGS
from .domain import Device, LEVELS, AUTH, PRIV, TYPES

def tr(text):
    return t(text)


def btn(text, slot=None, style=""):
    w = bind(QPushButton(), "setText", t(text))
    if slot:
        w.clicked.connect(lambda checked=False: slot())
    if style:
        w.setProperty("role", style)
    return w


def label(text, style=""):
    w = QLabel()
    if text:
        bind(w,"setText",t(text))
    w.setProperty("role", style)
    return w


def line(text="", placeholder="", secret=False, mono=False):
    w = QLineEdit(str(text))
    if placeholder:
        bind(w,"setPlaceholderText",t(placeholder))
    if secret:
        w.setEchoMode(QLineEdit.EchoMode.Password)
    if mono:
        w.setProperty("mono", True)
    return w


def secret_toggle(control):
    reveal = btn("action.show_community")
    reveal.setCheckable(True)
    def set_visible(visible):
        control.setEchoMode(QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password)
        bind(reveal,"setText",t("action.hide_community" if visible else "action.show_community"))
    reveal.toggled.connect(set_visible)
    return reveal


def combo(items):
    w = QComboBox()
    w._choice_keys=[]
    for value in items:
        if value in CATALOGS["en"]:
            caption=t(value)
        elif str(value).endswith(" (legacy)"):
            caption=t("choice.legacy",protocol=value.removesuffix(" (legacy)"))
        else:
            caption=value
        w.addItem(str(caption),value)
        w._choice_keys.append(caption)
    return w


def check(key):
    return bind(QCheckBox(),"setText",t(key))


def spin(low, high, initial, decimals=False):
    w = QDoubleSpinBox() if decimals else QSpinBox()
    w.setRange(low, high)
    if decimals:
        w.setDecimals(1)
        w.setSingleStep(.1)
    w.setValue(initial)
    return w


def row(*items, margins=0):
    w = QWidget()
    layout = QHBoxLayout(w)
    layout.setContentsMargins(margins,margins,margins,margins)
    layout.setSpacing(8)
    for item in items:
        if item is None:
            layout.addStretch()
        elif isinstance(item, tuple):
            layout.addWidget(*item)
        else:
            layout.addWidget(item)
    return w


def column(*items, margins=0):
    w = QWidget()
    layout = QVBoxLayout(w)
    layout.setContentsMargins(margins,margins,margins,margins)
    layout.setSpacing(8)
    for item in items:
        if item is None:
            layout.addStretch()
        elif isinstance(item, tuple):
            layout.addWidget(*item)
        else:
            layout.addWidget(item)
    return w


def field(title, control):
    w = column(label(title, "fieldLabel"), control)
    w.layout().setSpacing(3)
    bind(control,"setAccessibleName",t(title))
    return w


def card(widget):
    w = QFrame()
    w.setProperty("role", "card")
    layout = QVBoxLayout(w)
    layout.setContentsMargins(12,9,12,10)
    layout.addWidget(widget)
    return w


def scrolled(widget):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidget(widget)
    return scroll


def warn(owner, message):
    QMessageBox.warning(owner, tr('app.name'), str(explain(message) if isinstance(message, Exception) else render(message)))


def guarded(owner, callback):
    def run(*args):
        try:
            return callback(*args)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            warn(owner, exc)
    return run


class DeviceForm(QWidget):
    def __init__(self, device=Device()):
        super().__init__()
        self.host = line(mono=True)
        self.port = spin(1,65535,161)
        self.version = combo(("v1","v2c","v3"))
        self.community = line(secret=True)
        self.timeout = spin(.1,120,2,True)
        bind(self.timeout,"setSuffix",t("unit.seconds"))
        self.retries = spin(0,10,1)
        self.set_retries=spin(0,10,0)
        set_note=label("set.retry_warning","hint")
        set_note.setWordWrap(True)
        self.write_settings=row(field("set.retries",self.set_retries),(set_note,1))
        self.username = line()
        self.level = combo(LEVELS)
        self.auth = combo(AUTH)
        self.auth_password = line(secret=True)
        self.privacy = combo(PRIV)
        self.priv_password = line(secret=True)
        self.context = line(placeholder='hint.default')
        self.context_engine = line(placeholder='hint.automatic', mono=True)
        self.community_box = field('label.community',row((self.community,1),secret_toggle(self.community)))
        bind(self.community,"setAccessibleName",t("label.community"))
        top = row((field('label.host',self.host),4), (field('label.port',self.port),1),
                  (field('label.version',self.version),1), (self.community_box,3), (field('label.timeout',self.timeout),1),
                  (field('label.retries',self.retries),1))
        self.auth_boxes = [field('label.auth',self.auth), field('label.auth_pass',self.auth_password)]
        self.priv_boxes = [field('label.priv',self.privacy), field('label.priv_pass',self.priv_password)]
        self.usm = column(row((field('label.user',self.username),2),(field('label.level',self.level),2),
                              (field('label.context',self.context),2),(field('label.context_engine',self.context_engine),3)),
                          row(*[(w,1) for w in self.auth_boxes+self.priv_boxes]))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0,0,0,0)
        lay.setSpacing(7)
        lay.addWidget(top)
        lay.addWidget(self.usm)
        lay.addWidget(self.write_settings)
        self.write_settings.hide()
        self.version.currentTextChanged.connect(self.adjust_fields)
        self.level.currentTextChanged.connect(self.adjust_fields)
        self.set_device(device)

    def adjust_fields(self):
        v3 = self.version.currentText() == "v3"
        self.usm.setVisible(v3)
        self.community_box.setVisible(not v3)
        for w in self.auth_boxes:
            w.setVisible(self.level.currentText() != LEVELS[0])
        for w in self.priv_boxes:
            w.setVisible(self.level.currentText() == LEVELS[2])
        self.usm.layout().itemAt(1).widget().setVisible(self.level.currentText() != LEVELS[0])

    def set_device(self, device):
        for key in device.__dataclass_fields__:
            control = getattr(self,key)
            value = getattr(device,key)
            if isinstance(control,QComboBox):
                control.setCurrentIndex(control.findData(value))
            elif isinstance(control,QLineEdit):
                control.setText(value)
            else:
                control.setValue(value)
        self.adjust_fields()

    def device(self):
        data = {}
        for key in Device.__dataclass_fields__:
            control = getattr(self,key)
            if isinstance(control,QLineEdit):
                data[key] = control.text()
            elif isinstance(control,QComboBox):
                data[key] = control.currentData()
            else:
                data[key] = control.value()
        return Device(**data)


class GridModel(QAbstractTableModel):
    def __init__(self, columns, formatter=None):
        super().__init__()
        self.columns, self.rows, self.formatter = list(columns), [], formatter
        self.literal_columns=set()

    def caption(self,key):
        return key if key in self.literal_columns else header(key)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def value(self, record, key):
        return render(self.formatter(record, key) if self.formatter else record.get(key, ""))

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        record, key = self.rows[index.row()], self.columns[index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            return str(self.value(record,key))
        if role == Qt.ItemDataRole.ToolTipRole:
            return record.get("_tips", {}).get(key) or str(self.value(record,key))[:4000]
        if role == Qt.ItemDataRole.FontRole and key in ("OID","Source","Device","Engine ID","Timestamp","Index"):
            f = QFont(QApplication.font())
            f.setFamily("Consolas")
            return f
        if role == Qt.ItemDataRole.ForegroundRole and key == "Status" and self.value(record,key) in ("Error","Failed"):
            return QColor("#cc5345")
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole and section < len(self.columns):
            return self.caption(self.columns[section])
        return None

    def replace(self, records, columns=None):
        self.beginResetModel()
        self.rows = list(records)
        if columns is not None:
            self.columns = list(columns)
        self.endResetModel()

    def append(self, records, limit=None):
        if not records:
            return
        if limit and len(records) >= limit:
            self.replace(records[-limit:])
            return
        remove = max(0,len(self.rows)+len(records)-limit) if limit else 0
        if remove:
            self.beginRemoveRows(QModelIndex(),0,remove-1)
            del self.rows[:remove]
            self.endRemoveRows()
        start = len(self.rows)
        self.beginInsertRows(QModelIndex(),start,start+len(records)-1)
        self.rows.extend(records)
        self.endInsertRows()


class SortProxy(QSortFilterProxyModel):
    def lessThan(self, a, b):
        model = self.sourceModel()
        key = model.columns[a.column()]
        def sort_key(index):
            r = model.rows[index.row()]
            values=r.get("_sort", {})
            val=values[key] if key in values else model.value(r,key)
            if isinstance(val,tuple):
                return (0,val)
            if isinstance(val,(int,float)):
                return (1,val)
            return (2,str(val).casefold())
        return sort_key(a) < sort_key(b)


def serialize_table(path, headers, records):
    suffix = Path(path).suffix.lower()
    with Path(path).open("w", encoding="utf-8-sig" if suffix == ".csv" else "utf-8",newline="") as stream:
        if suffix == ".json":
            stream.write("[\n")
            for i, record in enumerate(records):
                if i:
                    stream.write(",\n")
                stream.write(json.dumps(dict(zip(headers,record)),ensure_ascii=False))
            stream.write("\n]\n")
        else:
            writer = csv.writer(stream,delimiter="," if suffix == ".csv" else "\t")
            writer.writerow(headers)
            writer.writerows(records)


def dialog_view_state(dialog, grid):
    return {"geometry":bytes(dialog.saveGeometry().toBase64()).decode(),
            "header":bytes(grid.view.horizontalHeader().saveState().toBase64()).decode()}


def restore_dialog_view(dialog, grid, settings):
    if settings.get("geometry"):
        dialog.restoreGeometry(QByteArray.fromBase64(settings["geometry"].encode()))
    if settings.get("header"):
        grid.view.horizontalHeader().restoreState(QByteArray.fromBase64(settings["header"].encode()))
        grid.fit_headers()


class Grid(QWidget):
    def __init__(self, columns, formatter=None):
        super().__init__()
        self.context_actions=None
        self.model = GridModel(columns, formatter)
        self.proxy = SortProxy()
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setFilterKeyColumn(-1)
        self.view = QTableView()
        self.view.setModel(self.proxy)
        self.view.setAlternatingRowColors(True)
        self.view.setShowGrid(False)
        self.view.setWordWrap(False)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.view.verticalHeader().hide()
        self.view.verticalHeader().setDefaultSectionSize(max(28,2*QApplication.font().pixelSize()))
        self.view.setSortingEnabled(True)
        self.view.sortByColumn(-1,Qt.SortOrder.AscendingOrder)
        h = self.view.horizontalHeader()
        h.setSectionsMovable(True)
        h.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        h.setDefaultSectionSize(120)
        h.setStretchLastSection(False)
        h.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        h.customContextMenuRequested.connect(lambda pos:self.column_menu(h.mapToGlobal(pos)))
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self.context)
        QShortcut(QKeySequence.StandardKey.Copy,self.view,activated=self.copy_selection)
        lay=QVBoxLayout(self)
        lay.setContentsMargins(0,0,0,0)
        lay.addWidget(self.view)

    def current(self):
        index = self.proxy.mapToSource(self.view.currentIndex())
        return self.model.rows[index.row()] if index.isValid() else None

    def column_menu(self, point):
        menu = QMenu(self)
        for i,key in enumerate(self.model.columns):
            act = menu.addAction(self.model.caption(key))
            act.setCheckable(True)
            act.setChecked(not self.view.isColumnHidden(i))
            act.toggled.connect(lambda shown, col=i:self.view.setColumnHidden(col,not shown))
        menu.exec(point)

    def context(self,pos):
        menu=QMenu(self)
        if self.context_actions:
            index=self.proxy.mapToSource(self.view.indexAt(pos))
            if index.isValid():
                self.context_actions(menu,self.model.rows[index.row()])
                menu.addSeparator()
        menu.addAction(tr('action.copy_cells'),self.copy_selection)
        menu.addAction(tr('action.copy_all'),self.copy_all)
        menu.addAction(tr('action.export'),self.export)
        menu.addAction(tr('action.columns'),lambda:self.column_menu(self.view.viewport().mapToGlobal(pos)))
        menu.exec(self.view.viewport().mapToGlobal(pos))

    def visible_columns(self):
        h=self.view.horizontalHeader()
        return [h.logicalIndex(i) for i in range(h.count()) if not self.view.isColumnHidden(h.logicalIndex(i))]

    def iter_values(self, columns):
        for i in range(self.proxy.rowCount()):
            r=self.model.rows[self.proxy.mapToSource(self.proxy.index(i,0)).row()]
            yield [self.model.value(r,self.model.columns[j]) for j in columns]

    def copy_selection(self):
        cells = self.view.selectionModel().selectedIndexes()
        groups = {}
        for cell in cells:
            groups.setdefault(cell.row(), {})[cell.column()] = cell.data()
        cols=[i for i in self.visible_columns() if any(i in line for line in groups.values())]
        self.clip([[groups[r].get(c,"") for c in cols] for r in sorted(groups)])

    def clip(self, rows):
        buf=io.StringIO()
        csv.writer(buf,delimiter="\t",lineterminator="\n").writerows(rows)
        QApplication.clipboard().setText(buf.getvalue().rstrip("\n"))

    def copy_all(self):
        cols=self.visible_columns()
        self.clip([[self.model.caption(self.model.columns[i]) for i in cols],*self.iter_values(cols)])

    def export(self):
        path,_=QFileDialog.getSaveFileName(self,tr('dialog.export_view'),"results.csv",t('dialog.table_files'))
        if path:
            cols=self.visible_columns()
            guarded(self,lambda:serialize_table(path,[self.model.caption(self.model.columns[i]) for i in cols],self.iter_values(cols)))()

    def fit_headers(self):
        header_view=self.view.horizontalHeader()
        font=QFont(QApplication.font())
        font.setWeight(QFont.Weight.DemiBold)
        metrics=QFontMetrics(font)
        for i,key in enumerate(self.model.columns):
            if not header_view.isSectionHidden(i):
                minimum=metrics.horizontalAdvance(self.model.caption(key))+max(22,metrics.height()+10)
                if header_view.sectionSize(i)<minimum:
                    header_view.resizeSection(i,minimum)

    def widths(self,*sizes):
        for i,size in enumerate(sizes):
            self.view.setColumnWidth(i,size)
        self.fit_headers()


class BindEditor(QWidget):
    def __init__(self):
        super().__init__()
        self.table=QTableWidget(0,3)
        self.table.setHorizontalHeaderLabels([tr('col.oid'),tr('col.type'),tr('col.value')])
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1,175)
        self.table.verticalHeader().hide()
        self.table.setMinimumHeight(105)
        lay=QVBoxLayout(self)
        lay.setContentsMargins(0,0,0,0)
        lay.addWidget(row(label('label.bindings',"section"),None,btn('action.add_binding',self.add),btn('action.remove',self.remove)))
        lay.addWidget(self.table)

    def add(self, oid="", kind="OCTET STRING", value=""):
        i=self.table.rowCount()
        self.table.insertRow(i)
        self.table.setItem(i,0,QTableWidgetItem(oid))
        w=combo(TYPES)
        w.setCurrentText(kind)
        self.table.setCellWidget(i,1,w)
        self.table.setItem(i,2,QTableWidgetItem(value))
        self.table.setCurrentCell(i,0)

    def remove(self):
        for i in sorted({idx.row() for idx in self.table.selectedIndexes()},reverse=True):
            self.table.removeRow(i)

    def set_values(self, values):
        self.table.setRowCount(0)
        for bind in values:
            self.add(*bind)

    def values(self):
        return [(self.table.item(i,0).text().strip(),self.table.cellWidget(i,1).currentText(),
                 self.table.item(i,2).text()) for i in range(self.table.rowCount())]


def edit_bindings(owner, values):
    dialog=QDialog(owner)
    dialog.setWindowTitle(tr('dialog.set'))
    layout=QVBoxLayout(dialog)
    editor=BindEditor()
    editor.set_values(values)
    layout.addWidget(editor)
    buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr('action.execute_set'))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.resize(750,320)
    return editor.values() if dialog.exec()==QDialog.DialogCode.Accepted else None

