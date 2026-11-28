from PySide6.QtCore import Qt,QPointF,QRectF
from PySide6.QtGui import QColor,QFont,QIcon,QPainter,QPalette,QPen,QPixmap
from PySide6.QtWidgets import QApplication,QTableView


def mark(size=64):
    pm=QPixmap(size,size)
    pm.fill(Qt.GlobalColor.transparent)
    p=QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size/64,size/64)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#087468"))
    p.drawRoundedRect(QRectF(1,1,62,62),14,14)
    pen=QPen(QColor("#d6fff1"),4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    for a,b in [((17,46),(17,19)),((17,19),(46,19)),((17,34),(36,34))]:
        p.drawLine(QPointF(*a),QPointF(*b))
    p.setBrush(QColor("#9ce5ac"))
    p.setPen(Qt.PenStyle.NoPen)
    for x,y in [(17,46),(36,34),(46,19)]:
        p.drawEllipse(QPointF(x,y),4.5,4.5)
    p.end()
    return QIcon(pm)


def apply_style(window):
    dark=window.state.get("theme")=="Dark"
    scale=int(window.state.get("scale","100%").strip("%"))/100
    px=round(window.state.get("font_size",16)*scale)
    bg,panel,ink,muted,border,accent,soft,alt,selection=(("#151e24","#1d292f","#e8f0ef","#b1c3be","#38494d","#70d8bb","#253e3b","#202e33","#315b53") if dark else
        ("#f1f5f4","#ffffff","#192d31","#526965","#cdd9d6","#086d60","#e5f2ed","#f7faf9","#c9e8dc"))
    app=QApplication.instance()
    font=QFont("Segoe UI")
    font.setPixelSize(px)
    app.setFont(font)
    palette=QPalette()
    for role,color in [(QPalette.ColorRole.Window,bg),(QPalette.ColorRole.WindowText,ink),(QPalette.ColorRole.Base,panel),
        (QPalette.ColorRole.AlternateBase,alt),(QPalette.ColorRole.Text,ink),(QPalette.ColorRole.Button,panel),
        (QPalette.ColorRole.ButtonText,ink),(QPalette.ColorRole.Highlight,selection),(QPalette.ColorRole.HighlightedText,ink),
        (QPalette.ColorRole.PlaceholderText,muted),(QPalette.ColorRole.ToolTipBase,panel),(QPalette.ColorRole.ToolTipText,ink)]:
        palette.setColor(role,QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(f"""
      QWidget {{ color:{ink}; font-family:"Segoe UI"; font-size:{px}px; }}
      QMainWindow,QDialog {{ background:{bg}; }}
      QLabel[role="brand"] {{ font-size:{int(px*1.55)}px; font-weight:700; }}
      QLabel[role="heading"] {{ font-size:{int(px*1.34)}px; font-weight:650; }}
      QLabel[role="section"] {{ font-size:{px+1}px; font-weight:650; }}
      QLabel[role="fieldLabel"], QLabel[role="hint"] {{ font-size:{max(12,px-2)}px; color:{muted}; }}
      QLabel[role="wordmark"] {{ font-size:{px+1}px; color:{muted}; }}
      QFrame[role="card"] {{ background:{panel}; border:1px solid {border}; border-radius:7px; }}
      QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox {{ background:{panel}; border:1px solid {border}; border-radius:4px;
        padding:{round(4*scale)}px {round(7*scale)}px; min-height:{round(px*1.23)}px; selection-background-color:{selection}; }}
      QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QDoubleSpinBox:focus {{ border-color:{accent}; }}
      QWidget[mono="true"] {{ font-family:Consolas; }}
      QPushButton {{ background:{panel}; border:1px solid {border}; border-radius:4px;
        padding:{round(5*scale)}px {round(11*scale)}px; min-height:{round(px*1.16)}px; }}
      QPushButton:hover {{ background:{soft};border-color:{accent}; }}
      QPushButton[role="primary"] {{ background:#087468; border-color:#087468; color:white; font-weight:650; }}
      QPushButton[role="primary"]:hover {{ background:#075b54; }}
      QPushButton:disabled {{ color:{muted};background:{bg};border-color:{border}; }}
      QTreeView,QTableView,QTextBrowser,QPlainTextEdit {{ background:{panel};alternate-background-color:{alt};
        border:1px solid {border};border-radius:4px; selection-background-color:{selection};selection-color:{ink}; }}
      QTextBrowser,QPlainTextEdit {{ padding:6px; }}
      QTreeView::item {{ min-height:{round(px*1.7)}px; }}
      QHeaderView::section {{ background:{soft};color:{ink};border:0; border-right:1px solid {border};
        border-bottom:1px solid {border}; padding:{round(5*scale)}px; font-size:{max(12,px-1)}px; font-weight:600; }}
      QTabWidget::pane {{ border:0; }}
      QTabBar::tab {{ background:{bg};color:{muted};padding:{round(6*scale)}px {round(11*scale)}px;
        border-bottom:2px solid transparent; }}
      QTabBar::tab:selected {{ color:{accent};background:{soft};border-bottom:2px solid {accent}; }}
      QTabBar#nav::tab {{ font-weight:600; padding:{round(9*scale)}px {round(13*scale)}px; }}
      QSplitter::handle {{ background:{border}; }}
      QSplitter::handle:horizontal {{ width:3px;margin:2px 0; }}
      QSplitter::handle:vertical {{ height:3px;margin:0 2px; }}
      QMenu {{ background:{panel};border:1px solid {border}; }}
      QMenu::item:selected {{ background:{selection}; }}
      QStatusBar {{ color:{muted}; }}
    """)
    for grid in window.findChildren(QTableView):
        grid.verticalHeader().setDefaultSectionSize(max(28,round(px*2)))

