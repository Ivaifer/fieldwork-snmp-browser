"""Shared Qt controls, virtual data grids and tabular export."""
import csv
import io
import json
from pathlib import Path

from PySide6.QtCore import Qt, QByteArray, QAbstractTableModel, QModelIndex, QRect, QSize, QSignalBlocker, QSortFilterProxyModel
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLayout, QLineEdit, QMenu,
    QMessageBox, QPushButton, QScrollArea, QSpinBox, QTableView, QTableWidget, QTableWidgetItem,
    QToolButton, QVBoxLayout, QWidget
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


def secret_toggle(control, name="label.community"):
    reveal = btn("action.show_community")
    reveal.setCheckable(True)
    def set_visible(visible):
        control.setEchoMode(QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password)
        caption = t("action.hide_community" if visible else "action.show_community")
        bind(reveal,"setText",caption)
        bind(reveal,"setAccessibleName",t("action.secret_visibility",action=caption,field=t(name)))
    reveal.toggled.connect(set_visible)
    set_visible(False)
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


class WrappingLayout(QLayout):
    """Keep control order and wrap before a row exceeds its available width."""
    def __init__(self):
        super().__init__()
        self.items = []
        self.stretches = {}
        self.setContentsMargins(0,0,0,0)
        self.setSpacing(8)

    def addItem(self, item):
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, index):
        return self.items[index] if 0 <= index < len(self.items) else None

    def takeAt(self, index):
        if 0 <= index < len(self.items):
            item=self.items.pop(index)
            self.stretches.pop(item.widget(),None)
            return item
        return None

    def expandingDirections(self):
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self):
        return True

    def minimumSize(self):
        sizes = [item.minimumSize() for item in self.items if not item.isEmpty()]
        return QSize(max((size.width() for size in sizes),default=0),
                     max((size.height() for size in sizes),default=0))

    def sizeHint(self):
        return self.minimumSize()

    def heightForWidth(self, width):
        return self.arrange(QRect(0,0,width,0),False)

    def setGeometry(self, geometry):
        super().setGeometry(geometry)
        self.arrange(geometry,True)

    def arrange(self, rect, place):
        gap = self.spacing()
        rows = []
        current, used = [], 0
        for item in self.items:
            if item.isEmpty():
                continue
            width = item.minimumSize().width()
            if current and used + gap + width > rect.width():
                rows.append((current,used))
                current, used = [], 0
            used += width + (gap if current else 0)
            current.append((item,width,self.stretches.get(item.widget(),0)))
        if current:
            rows.append((current,used))
        y = rect.y()
        for items, used in rows:
            extra = max(0,rect.width()-used)
            weight = sum(stretch for _,_,stretch in items)
            widths = [width + (extra*stretch//weight if weight else 0) for _,width,stretch in items]
            heights = [max(item.minimumSize().height(),item.heightForWidth(width))
                       if item.hasHeightForWidth() else item.sizeHint().height()
                       for (item,_,_),width in zip(items,widths)]
            height = max(heights)
            if place:
                x = rect.x()
                for (item,_,_),width,item_height in zip(items,widths,heights):
                    item.setGeometry(QRect(x,y+(height-item_height)//2,width,item_height))
                    x += width + gap
            y += height + gap
        return max(0,y-rect.y()-gap)


def wrapping_row(*items):
    widget = QWidget()
    layout = WrappingLayout()
    widget.setLayout(layout)
    for entry in items:
        control,stretch = entry if isinstance(entry,tuple) else (entry,0)
        layout.stretches[control] = stretch
        layout.addWidget(control)
    policy = widget.sizePolicy()
    policy.setHeightForWidth(True)
    widget.setSizePolicy(policy)
    return widget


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


def secret_field(title, control):
    reveal = secret_toggle(control,title)
    container = field(title,row((control,1),reveal))
    bind(control,"setAccessibleName",t(title))
    return container,reveal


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
    def __init__(self, device=Device(), security_expanded=None):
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
        self.write_settings=wrapping_row(field("set.retries",self.set_retries),(set_note,1))
        self.username = line()
        self.level = combo(LEVELS)
        self.auth = combo(AUTH)
        self.auth_password = line(secret=True)
        self.privacy = combo(PRIV)
        self.priv_password = line(secret=True)
        self.context = line(placeholder='hint.default')
        self.context_engine = line(placeholder='hint.automatic', mono=True)
        bind(self.level,"setToolTip",t("hint.v3_level"))
        bind(self.context_engine,"setToolTip",t("hint.context_engine"))
        self.community_box,self.community_reveal = secret_field("label.community",self.community)
        top = wrapping_row((field('label.host',self.host),4), (field('label.port',self.port),1),
                  (field('label.version',self.version),1), (self.community_box,3), (field('label.timeout',self.timeout),1),
                  (field('label.retries',self.retries),1))
        auth_pass,self.auth_reveal = secret_field("label.auth_pass",self.auth_password)
        priv_pass,self.priv_reveal = secret_field("label.priv_pass",self.priv_password)
        self.auth_boxes = [field('label.auth',self.auth),auth_pass]
        self.priv_boxes = [field('label.priv',self.privacy),priv_pass]
        self.algorithms = wrapping_row(*[(w,1) for w in self.auth_boxes+self.priv_boxes])
        self.security_fields = column(wrapping_row((field('label.user',self.username),2),(field('label.level',self.level),2),
                              (field('label.context',self.context),2),(field('label.context_engine',self.context_engine),3)),
                          self.algorithms)
        self.security_toggle = bind(QToolButton(),"setText",t("label.v3_security"))
        self.security_toggle.setCheckable(True)
        self.security_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.security_summary = label("","hint")
        self.security_summary.setWordWrap(True)
        self.usm = column(row(self.security_toggle,(self.security_summary,1)),self.security_fields)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0,0,0,0)
        lay.setSpacing(7)
        lay.addWidget(top)
        lay.addWidget(self.usm)
        lay.addWidget(self.write_settings)
        self.write_settings.hide()
        self.security_toggle.toggled.connect(self.expand_security)
        self.version.currentTextChanged.connect(self.version_changed)
        self.level.currentTextChanged.connect(self.adjust_fields)
        self.username.textChanged.connect(self.update_security_summary)
        self.set_device(device)
        if security_expanded is not None:
            self.expand_security(security_expanded)

    def version_changed(self):
        if self.version.currentText() == "v3" and not self.username.text():
            self.expand_security(True)
        self.adjust_fields()

    def update_security_summary(self):
        bind(self.security_summary,"setText",t("status.v3_summary",
             user=self.username.text()[:32] or t("status.v3_no_user"),level=self.level.currentText()))

    def expand_security(self, expanded):
        with QSignalBlocker(self.security_toggle):
            self.security_toggle.setChecked(expanded)
        self.adjust_fields()

    def adjust_fields(self):
        v3 = self.version.currentText() == "v3"
        expanded = self.security_toggle.isChecked()
        self.usm.setVisible(v3)
        self.community_box.setVisible(not v3)
        self.security_fields.setVisible(expanded)
        self.security_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.update_security_summary()
        if v3:
            self.community_reveal.setChecked(False)
        if not (v3 and expanded and self.level.currentText()!=LEVELS[0]):
            self.auth_reveal.setChecked(False)
        if not (v3 and expanded and self.level.currentText()==LEVELS[2]):
            self.priv_reveal.setChecked(False)
        for w in self.auth_boxes:
            w.setVisible(self.level.currentText() != LEVELS[0])
        for w in self.priv_boxes:
            w.setVisible(self.level.currentText() == LEVELS[2])
        self.algorithms.setVisible(self.level.currentText() != LEVELS[0])

    def set_device(self, device):
        for reveal in (self.community_reveal,self.auth_reveal,self.priv_reveal):
            reveal.setChecked(False)
        for key in device.__dataclass_fields__:
            control = getattr(self,key)
            value = getattr(device,key)
            if isinstance(control,QComboBox):
                control.setCurrentIndex(control.findData(value))
            elif isinstance(control,QLineEdit):
                control.setText(value)
            else:
                control.setValue(value)
        if device.version == "v3":
            try:
                device.validate()
            except ValueError:
                self.expand_security(True)
            else:
                self.expand_security(False)
        else:
            self.adjust_fields()

    def validated_device(self):
        try:
            return self.device().validate()
        except ValueError as exc:
            control = {"error.user":self.username,"error.auth":self.auth_password,"error.privacy":self.priv_password,
                       "error.engine_hex":self.context_engine,"error.engine_len":self.context_engine}.get(
                           getattr(exc.args[0],"key",""))
            if control is not None:
                self.expand_security(True)
                control.setFocus()
            raise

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
            "header":grid.save_header()}


def restore_dialog_view(dialog, grid, settings):
    if settings.get("geometry"):
        dialog.restoreGeometry(QByteArray.fromBase64(settings["geometry"].encode()))
    if settings.get("header"):
        grid.restore_header(settings["header"])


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
        self.preferred_widths = {}
        self.fitting_headers = False
        h.sectionResized.connect(self.remember_width)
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
        self.fitting_headers = True
        try:
            for i,key in enumerate(self.model.columns):
                if not header_view.isSectionHidden(i):
                    minimum=metrics.horizontalAdvance(self.model.caption(key))+max(22,metrics.height()+10)
                    preferred=self.preferred_widths.get(i,header_view.defaultSectionSize())
                    header_view.resizeSection(i,max(preferred,minimum))
        finally:
            self.fitting_headers = False

    def remember_width(self, index, old, size):
        if not self.fitting_headers and old>0 and size>0:
            self.preferred_widths[index]=size

    def restore_header(self, saved):
        view=self.view.horizontalHeader()
        if view.restoreState(QByteArray.fromBase64(saved.encode())):
            with QSignalBlocker(view):
                for i in range(view.count()):
                    hidden=view.isSectionHidden(i)
                    if hidden:
                        view.showSection(i)
                    self.preferred_widths[i]=view.sectionSize(i)
                    if hidden:
                        view.hideSection(i)
        self.fit_headers()

    def save_header(self):
        view=self.view.horizontalHeader()
        self.fitting_headers=True
        try:
            with QSignalBlocker(view):
                for i,width in self.preferred_widths.items():
                    if i<view.count():
                        view.resizeSection(i,width)
                return bytes(view.saveState().toBase64()).decode()
        finally:
            self.fitting_headers=False
            self.fit_headers()

    def widths(self,*sizes):
        self.preferred_widths=dict(enumerate(sizes))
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

