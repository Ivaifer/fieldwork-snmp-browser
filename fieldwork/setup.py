"""First-run preferences and the built-in quick start."""
from PySide6.QtWidgets import QDialog, QTextBrowser, QVBoxLayout

from .i18n import bind, t
from .style import appearance_colors, apply_style
from .widgets import btn, card, column, combo, field, label, row, scrolled, spin, wrapping_row


MIB_MODES = ("mib.on_demand", "mib.all_builtin")
APPEARANCE_SCALES = ("85%", "100%", "110%", "125%", "150%", "175%", "200%")


def appearance_controls(state):
    theme=combo(("choice.light","choice.dark"))
    theme.setCurrentIndex(int(state.get("theme")=="Dark"))
    size=spin(12,24,state.get("font_size",16))
    size.setSuffix(" DIP")
    scale=combo(APPEARANCE_SCALES)
    scale.setCurrentText(state.get("scale","100%"))
    return theme,size,scale


def appearance_values(theme, size, scale):
    return {"theme":("Light","Dark")[theme.currentIndex()],"font_size":size.value(),"scale":scale.currentData()}


class FirstRunDialog(QDialog):
    def __init__(self):
        super().__init__()
        self.state={}
        apply_style(self)
        bind(self,"setWindowTitle",t("setup.title"))
        self.theme,self.size,self.scale=appearance_controls({})
        self.mib_mode=combo(MIB_MODES)
        self.preview=label("setup.preview")
        self.preview.setWordWrap(True)
        hint=label("setup.mib_hint","hint")
        hint.setWordWrap(True)
        content=column(wrapping_row(field("label.theme",self.theme),field("label.font",self.size),
                                    field("label.scale",self.scale)),
                       card(self.preview),field("mib.mode",self.mib_mode),hint,None)
        layout=QVBoxLayout(self)
        layout.addWidget(label("setup.title","heading"))
        layout.addWidget(scrolled(content),1)
        start=btn("setup.start",self.accept,"primary")
        start.setDefault(True)
        layout.addWidget(row(btn("setup.skip",self.reject),None,start))
        self.theme.currentIndexChanged.connect(self.update_preview)
        self.size.valueChanged.connect(self.update_preview)
        self.scale.currentIndexChanged.connect(self.update_preview)
        self.update_preview()
        self.resize(620,450)

    def update_preview(self):
        values=appearance_values(self.theme,self.size,self.scale)
        _,panel,ink,_,border,*_=appearance_colors(values["theme"]=="Dark")
        px=round(values["font_size"]*int(values["scale"].rstrip("%"))/100)
        self.preview.setStyleSheet(f"background:{panel};color:{ink};border:1px solid {border};"
                                   f"padding:10px;font-size:{px}px;")

    def preferences(self):
        if self.result()!=QDialog.DialogCode.Accepted:
            return {"standard_mibs":False}
        return {**appearance_values(self.theme,self.size,self.scale),
                "standard_mibs":self.mib_mode.currentIndex()==1}


def load_startup_state(store):
    first_run=not store.path.exists()
    state=store.load()
    if first_run:
        setup=FirstRunDialog()
        setup.exec()
        state.update(setup.preferences())
        store.save(state)
        setup.deleteLater()
    return state


class HelpDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        bind(self,"setWindowTitle",t("action.help"))
        guide=bind(QTextBrowser(),"setMarkdown",t("help.quick_start"))
        layout=QVBoxLayout(self)
        layout.addWidget(guide,1)
        layout.addWidget(row(None,btn("action.close",self.accept)))
        self.resize(740,620)
