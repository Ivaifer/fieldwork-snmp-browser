"""Periodic GET on one explicitly selected OID, with an integer-precise chart."""
import asyncio
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QByteArray
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import QDialog, QSplitter, QVBoxLayout, QWidget

from .domain import now
from .i18n import bind, explain, t
from .network import Client, RequestError
from .observations import OidSampler, Sample, counter_rate, endpoint
from .widgets import Grid, btn, column, combo, dialog_view_state, field, guarded, label, line, restore_dialog_view, row, scrolled, spin


class TrendChart(QWidget):
    def __init__(self, model, mode):
        super().__init__()
        self.model, self.mode = model, mode
        self.setMinimumHeight(170)
        bind(self, "setAccessibleName", t("poll.chart"))
        mode.currentIndexChanged.connect(lambda _:self.update())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        painter.fillRect(self.rect(), palette.color(QPalette.ColorRole.Base))
        painter.setPen(palette.color(QPalette.ColorRole.Text))
        rows = self.model.rows
        key = "_rate" if self.mode.currentIndex() else "_number"
        numeric = [r[key] for r in rows if r[key] is not None]
        if not numeric:
            message = t("poll.no_rates" if self.mode.currentIndex() else "poll.no_numbers")
            painter.drawText(self.rect().adjusted(12,8,-12,-8), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, message)
            return
        low, high = min(numeric), max(numeric)
        ticks = [low]
        if high != low:
            mid = low + ((high-low)//2 if isinstance(low,int) and isinstance(high,int) else (high-low)/2)
            if low < mid < high:
                ticks.append(mid)
            ticks.append(high)
        captions = [str(n) if isinstance(n,int) else f"{n:.6g}" for n in ticks]
        metrics = painter.fontMetrics()
        left = max(metrics.horizontalAdvance(s) for s in captions) + 18
        area = QRectF(left, metrics.height()+4, max(1,self.width()-left-16),
                      max(1,self.height()-3*metrics.height()-12))
        start, end = rows[0]["_at"], rows[-1]["_at"]
        def x(at):
            return area.left() + (at-start)/(end-start)*area.width() if end>start else area.center().x()
        def y(val):
            return area.bottom() - (val-low)/(high-low)*area.height() if high>low else area.center().y()
        for value, caption in zip(ticks,captions):
            height = y(value)
            painter.setPen(palette.color(QPalette.ColorRole.Mid))
            painter.drawLine(QPointF(area.left(),height),QPointF(area.right(),height))
            painter.setPen(palette.color(QPalette.ColorRole.Text))
            painter.drawText(QRectF(2,height-metrics.height(),left-10,2*metrics.height()),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, caption)
        painter.drawText(QPointF(area.left(),area.bottom()+metrics.height()+5),rows[0]["Timestamp"][11:19])
        if len(rows)>1:
            caption=rows[-1]["Timestamp"][11:19]
            painter.drawText(QPointF(area.right()-metrics.horizontalAdvance(caption),area.bottom()+metrics.height()+5),caption)
        color = QColor("#096e60" if palette.color(QPalette.ColorRole.Base).lightness()>128 else "#78dcc4")
        painter.setPen(QPen(color,2))
        path=QPainterPath()
        connected=False
        for record in rows:
            value=record[key]
            if value is None:
                connected=False
                continue
            point=QPointF(x(record["_at"]),y(value))
            if connected and not record["_break"]:
                path.lineTo(point)
            else:
                path.moveTo(point)
                painter.drawEllipse(point,2,2)
            connected=True
        painter.drawPath(path)


class PollDialog(QDialog):
    def __init__(self, session):
        super().__init__(session.main)
        self.session, self.main = session, session.main
        bind(self,"setWindowTitle",t("poll.title"))
        self.host = label("", "hint")
        self.oid = line(mono=True, placeholder="hint.oid")
        self.interval = spin(1,86400,session.poll_settings.get("interval",5))
        bind(self.interval,"setSuffix",t("unit.seconds"))
        self.start = btn("poll.start",guarded(self,self.begin),"primary")
        self.stop = btn("action.stop",self.halt)
        self.stop.setEnabled(False)
        self.mode=combo(("poll.values","poll.rates"))
        self.mode.setCurrentIndex(int(bool(session.poll_settings.get("rate"))))
        self.grid=Grid(("Timestamp","Type","Value","Rate","Status"))
        self.grid.widths(238,145,250,155,210)
        self.chart=TrendChart(self.grid.model,self.mode)
        self.split=QSplitter(Qt.Orientation.Vertical)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.chart)
        self.split.addWidget(self.grid)
        self.split.setSizes([245,210])
        if saved:=session.poll_settings.get("split"):
            self.split.restoreState(QByteArray.fromBase64(saved.encode()))
        self.status=label("status.ready","hint")
        self.status.setWordWrap(True)
        form=row((field("label.oid",self.oid),4),field("label.interval",self.interval),self.start,self.stop)
        content=column(self.host,form,row((field("poll.series",self.mode),1),None,btn("action.export",self.grid.export)),
                       (self.split,1),self.status)
        layout=QVBoxLayout(self)
        layout.addWidget(scrolled(content))
        self.resize(1000,620)
        restore_dialog_view(self,self.grid,session.poll_settings)
        self.task=None
        self.generation=0
        self.previous=None
        self.sample_device=None
        self.oid.textChanged.connect(self.clear_samples)

    def clear_samples(self, *_):
        if not self.task and self.grid.model.rows:
            self.grid.model.replace([])
            self.previous=None
            self.chart.update()
            bind(self.status,"setText",t("status.ready"))

    def prepare(self, oid):
        if not self.task:
            device=self.session.form.device()
            if self.sample_device != device:
                self.clear_samples()
            self.host.setText(f"{endpoint(device)}   SNMP {device.version}")
            self.oid.setText(oid)
        self.show()
        self.raise_()
        self.activateWindow()

    def settings(self):
        return {**dialog_view_state(self,self.grid),"interval":self.interval.value(), "rate":bool(self.mode.currentIndex()),
                "split":bytes(self.split.saveState().toBase64()).decode()}

    def controls(self, running):
        for w in (self.start,self.oid,self.interval):
            w.setEnabled(not running)
        self.stop.setEnabled(running)

    def begin(self):
        if self.task:
            return
        device=self.session.form.device().validate()
        oid=self.main.catalog.resolve(self.oid.text())
        interval=self.interval.value()
        self.sample_device=device
        self.host.setText(f"{endpoint(device)}   SNMP {device.version}")
        self.grid.model.replace([])
        self.chart.update()
        self.previous=None
        self.generation+=1
        generation=self.generation
        self.controls(True)
        bind(self.status,"setText",t("poll.running"))
        async def run():
            client=Client(device,lambda f:self.main.trace_from_worker(f,"Polling"),lambda:self.main.capture)
            sampler=OidSampler(client,oid)
            try:
                while True:
                    try:
                        sample=await sampler.read()
                    except (ValueError, OSError, RequestError) as exc:
                        sample=Sample(now(),time.monotonic(),None,error=explain(exc))
                    self.main.bridge.post(self.accept_sample,generation,sample)
                    await asyncio.sleep(interval)
            finally:
                client.close()
        def done(_,error):
            if generation!=self.generation or self.main.closing or self.session.retired:
                return
            self.task=None
            self.controls(False)
            bind(self.status,"setText",error or t("status.stopped"))
        self.task=self.main.bridge.submit(run(),done)

    def accept_sample(self, generation, sample):
        if generation!=self.generation or self.main.closing or self.session.retired:
            return
        rate,reason=counter_rate(self.previous,sample)
        binding=sample.binding
        status=sample.error or (t(reason) if reason else "OK")
        number=binding.number if binding else None
        value=self.main.catalog.present(binding) if binding else ""
        record={"Timestamp":sample.timestamp,"Type":binding.type if binding else "","Value":value,
                "Rate":f"{rate:.6g}" if rate is not None else "", "Status":status,
                "_at":sample.at,"_number":number,"_rate":rate,"_break":reason in ("poll.discontinuity","poll.decreased"),
                "_sort":{"Value":number if number is not None else value,"Rate":rate if rate is not None else ""}}
        self.grid.model.append([record],3600)
        self.previous=sample
        self.chart.update()
        bind(self.status,"setText",t("poll.last",time=sample.timestamp[11:23],status=status))

    def halt(self):
        self.generation+=1
        if self.task:
            self.task.cancel()
            self.task=None
        self.controls(False)
        bind(self.status,"setText",t("status.stopped"))

    def done(self, result):
        self.halt()
        self.session.poll_settings=self.settings()
        super().done(result)

