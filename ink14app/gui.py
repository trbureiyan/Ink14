"""Spanish desktop UI. Printer and database work run outside the GUI thread."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from html import escape
import json
from math import ceil
from pathlib import Path

from PySide6.QtCore import QByteArray, QDateTime, Qt, QTimer
from PySide6.QtGui import QFont, QIcon, QPalette, QColor
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QInputDialog, QLabel, QMainWindow,
    QMessageBox, QProgressBar, QPushButton, QSpinBox, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import home
from .cli import TZ
from .icons import pixmap
from .pattern import svg
from .windows import queues

STATES = dict(SCHEDULED="Programado", DUE="Vencido", WAITING_FOR_PRINTER="Impresora inaccesible",
              WAITING_FOR_USER="Requiere intervención", SNOOZED="Pospuesto",
              SUBMITTING="Enviando", PRINTING="En cola", UNVERIFIED="Por verificar",
              COMPLETED="Confirmado", FAILED="Error", REMINDER="Recordatorio")
COLORS = {"K": ("Negro", "#8c8d91"), "C": ("Cian", "#00aeba"),
          "M": ("Magenta", "#d74d84"), "Y": ("Amarillo", "#c19b21")}
THEMES = {
    True: dict(bg="#141516", fg="#f2efe8", muted="#a9a8a3", line="#303234", panel="#1f2123", accent="#00aeba",
               on_accent="#04272a", success="#5cc98b", warning="#e0a93b", danger="#ec6f6f"),
    False: dict(bg="#f7f5ef", fg="#1f201e", muted="#5f605b", line="#dcd9d0", panel="#ffffff", accent="#00727a",
                on_accent="#ffffff", success="#23804f", warning="#8a6100", danger="#b3261e"),
}
ACTION_ICONS = dict(print="printer", confirm="check", check="refresh", settings="settings")


def when(value):
    return datetime.fromtimestamp(value, TZ).strftime("%d/%m/%Y · %H:%M") if value else "—"


def readable(evidence):
    if evidence and evidence.startswith('{"interval"'):
        return f"Intervalo de {json.loads(evidence)['interval']} días"
    return evidence or ""


def literal(text):
    """Qt renders markup in tooltips; show outside text exactly as it came."""
    return f"<p style='white-space:pre-wrap'>{escape(text)}</p>" if text else ""


def action(text, fn, name=""):
    b = QPushButton(text)
    b.setObjectName(name)
    b.clicked.connect(fn)
    return b


def label(name="", centered=False):
    item = QLabel()
    item.setObjectName(name)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setWordWrap(True)
    if centered:
        item.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return item


def apply_theme(app, dark):
    c = THEMES[dark]
    palette = QPalette()
    for role, color in [(QPalette.ColorRole.Window, c["bg"]), (QPalette.ColorRole.WindowText, c["fg"]),
                        (QPalette.ColorRole.Base, c["panel"]), (QPalette.ColorRole.Text, c["fg"]),
                        (QPalette.ColorRole.ButtonText, c["fg"]), (QPalette.ColorRole.Button, c["panel"]),
                        (QPalette.ColorRole.Highlight, c["accent"]),
                        (QPalette.ColorRole.HighlightedText, c["on_accent"])]:
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet("""
        QWidget {{ color: {fg}; }}
        QToolTip {{ background: {panel}; color: {fg}; border: 1px solid {line}; }}
        QLabel#title {{ font-size: 22px; font-weight: 600; }}
        QLabel#muted {{ color: {muted}; }}
        QLabel#section {{ font-weight: 600; margin-top: 8px; }}
        QPushButton {{ background: {panel}; border: 1px solid {line}; border-radius: 6px; padding: 8px 14px; }}
        QPushButton:hover {{ border-color: {muted}; }}
        QPushButton[emphasis="true"] {{ background: {accent}; color: {on_accent}; border-color: {accent};
                                        font-weight: 600; }}
        QPushButton#flat {{ background: transparent; border-color: transparent; color: {muted};
                            padding: 4px 8px; }}
        QPushButton:focus, QComboBox:focus {{ border: 2px solid {accent}; }}
        QPushButton[emphasis="true"]:focus {{ border: 2px solid {fg}; }}
        QComboBox {{ background: {panel}; border: 1px solid {line}; border-radius: 6px; padding: 4px 8px; }}
        QTabWidget::pane {{ border: 0; border-top: 1px solid {line}; }}
        QTabBar::tab {{ background: transparent; color: {muted}; padding: 8px 14px;
                        border-bottom: 2px solid transparent; }}
        QTabBar::tab:selected {{ color: {fg}; border-bottom: 2px solid {accent}; }}
        QTableWidget {{ background: {panel}; border: 1px solid {line}; gridline-color: {line}; }}
        QHeaderView::section {{ background: {bg}; color: {muted}; border: 0; padding: 5px; }}
        QProgressBar {{ background: {line}; border: 0; border-radius: 3px; }}
        QProgressBar::chunk {{ border-radius: 3px; }}
    """.format(**c))


class Window(QMainWindow):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.future = None
        self.timer = QTimer(self, interval=80)
        self.timer.timeout.connect(self.finish)
        # A page can stay queued long after send() returns. Only reconciles; never sends.
        self.follow = QTimer(self, interval=3000)
        self.follow.timeout.connect(lambda: self.work(self.app.run))
        self.setWindowTitle("INK / 14")
        self.resize(640, 540)
        self.setMinimumSize(580, 500)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(22, 10, 22, 12)
        self.dark = None
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.home_tab()
        self.history_tab()
        self.config_tab()
        self.message = label("muted")
        layout.addWidget(self.message)
        self.render()
        QTimer.singleShot(0, lambda: self.work(self.sync))

    def panel(self, title):
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(4, 14, 4, 4)
        self.tabs.addTab(page, title)
        return box

    def home_tab(self):
        box = self.panel("&Inicio")
        box.addStretch(2)
        self.glyph = label(centered=True)
        self.state = label("title", centered=True)
        self.note = label("muted", centered=True)
        for widget in (self.glyph, self.state, self.note):
            box.addWidget(widget)
        box.addSpacing(16)
        row = QHBoxLayout()
        row.addStretch()
        self.primary = action("", self.primary_action)
        self.retry = action("&No salió", self.retry_action)
        self.snooze_button = action("&Posponer", self.snooze)
        for button in (self.primary, self.retry, self.snooze_button):
            row.addWidget(button)
        row.addStretch()
        box.addLayout(row)
        box.addStretch(3)
        inks = QHBoxLayout()
        inks.setSpacing(16)
        self.tanks = {}
        for channel, (_, hexcolor) in COLORS.items():
            column = QVBoxLayout()
            bar = QProgressBar(textVisible=False)
            bar.setFixedHeight(6)
            bar.setStyleSheet(f"QProgressBar::chunk {{ background: {hexcolor}; }}")
            caption = label("muted")
            column.addWidget(bar)
            column.addWidget(caption)
            column.addStretch()
            inks.addLayout(column, 1)
            self.tanks[channel] = bar, caption
        box.addLayout(inks)
        box.addSpacing(8)
        row = QHBoxLayout()
        self.signal = label()
        self.signal.setWordWrap(False)
        self.operating = label("muted")
        row.addWidget(self.signal)
        row.addWidget(self.operating, 1)
        self.preview_button = action("&Vista previa", self.preview, "flat")
        self.check_button = action("Compro&bar", lambda: self.work(self.sync), "flat")
        row.addWidget(self.preview_button)
        row.addWidget(self.check_button)
        box.addLayout(row)

    def history_tab(self):
        box = self.panel("&Historial")
        heading = label("section")
        heading.setText("Mantenimiento")
        box.addWidget(heading)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Fecha", "Ciclo", "Estado", "Evidencia"])
        self.ink_status = label("section")
        self.ink_history = QTableWidget(0, 4)
        self.ink_history.setHorizontalHeaderLabels(["Fecha", "Canal", "Lectura", "Fuente"])
        for table in (self.table, self.ink_history):
            table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            table.horizontalHeader().setStretchLastSection(True)
            table.verticalHeader().setVisible(False)
            table.setColumnWidth(0, 130)
            table.setColumnWidth(1, 80)
        box.addWidget(self.table, 1)
        box.addWidget(self.ink_status)
        box.addWidget(self.ink_history, 1)

    def paint_icons(self):
        colors = THEMES[self.dark]
        for index, name in enumerate(("home", "history", "settings")):
            self.tabs.setTabIcon(index, QIcon(pixmap(name, colors["muted"])))
        for button, name in ((self.retry, "x"), (self.snooze_button, "clock")):
            button.setIcon(QIcon(pixmap(name, colors["fg"])))
        for button, name in ((self.preview_button, "eye"), (self.check_button, "refresh")):
            button.setIcon(QIcon(pixmap(name, colors["muted"])))
        self.signal.setPixmap(pixmap("wifi", colors["muted"], 16))

    def config_tab(self):
        box = self.panel("&Ajustes")
        form = QFormLayout()
        cfg = self.app.settings()
        self.inputs = {}
        for key, label, options in [
            ("queue", "Impresora", [(s, s) for s in queues()]),
            ("mode", "Modo", [("Asistido", "assisted"), ("Automático", "automatic"), ("Manual", "manual")]),
            ("theme", "Tema", [("Oscuro", "dark"), ("Claro", "light")]),
            ("paper", "Papel", [("A4", "A4"), ("Carta", "Letter")]),
            ("size", "Patrón", [("Reducido", "small"), ("Mediano", "medium")]),
        ]:
            control = QComboBox()
            if key == "queue":
                control.addItem("Sin seleccionar", "")
            for title, val in options:
                control.addItem(title, val)
            control.setCurrentIndex(max(0, control.findData(cfg[key])))
            form.addRow(label, control)
            self.inputs[key] = control
        for key, title, lo, hi in [("interval", "Intervalo (días)", 1, 365),
                                  ("start", "Notificar desde (hora Bogotá)", 0, 23),
                                  ("end", "Notificar hasta (hora Bogotá)", 0, 23)]:
            s = QSpinBox()
            s.setRange(lo, hi)
            s.setValue(cfg[key])
            form.addRow(title, s)
            self.inputs[key] = s
        for key, title in [("enabled", "Activar comprobación programada"),
                           ("periodic_ink", "Consultar tinta incluso sin mantenimiento vencido")]:
            cb = QCheckBox(title)
            cb.setChecked(cfg[key])
            form.addRow(cb)
            self.inputs[key] = cb
        box.addLayout(form)
        box.addWidget(action("&Guardar ajustes", self.save), alignment=Qt.AlignmentFlag.AlignLeft)
        box.addStretch()

    def save(self):
        values = {key: (w.currentData() if isinstance(w, QComboBox) else
                        w.isChecked() if isinstance(w, QCheckBox) else w.value())
                  for key, w in self.inputs.items()}
        cfg = self.app.settings()
        if values["queue"] != cfg["queue"]:
            values.update(uri="", identity="", pin="")
        if values["mode"] == "automatic" and cfg["mode"] != "automatic":
            if QMessageBox.question(self, "Modo automático",
                                    "¿Autorizar una página física cuando venza cada ciclo?") != QMessageBox.StandardButton.Yes:
                return
        def update():
            self.app.configure(**values)
            return "Ajustes guardados."
        self.work(update)

    def work(self, fn):
        if self.future is not None:
            return
        self.tabs.setEnabled(False)
        self.message.setText("Comprobando…")
        self.future = self.pool.submit(fn)
        self.timer.start()

    def finish(self):
        if self.future is None or not self.future.done():
            return
        self.timer.stop()
        try:
            result = self.future.result()
            self.message.setText(result if isinstance(result, str) else "")
        except Exception as exc:
            self.message.setText(str(exc))
        self.future = None
        self.tabs.setEnabled(True)
        self.render()

    def sync(self):
        with self.app.lock(wait=True) as locked:
            if locked:
                self.app.printer.probe(full=True)
            else:
                return "Otra comprobación está en curso."
        c = self.app.status()
        if c["state"] in {"PRINTING", "SUBMITTING", "UNVERIFIED"}:
            self.app.run()

    def render(self):
        cfg, c = self.app.settings(), self.app.status()
        dark = cfg["theme"] == "dark"
        if dark != self.dark:
            self.dark = dark
            apply_theme(QApplication.instance(), dark)
            self.paint_icons()
        colors, now = THEMES[dark], self.app.now()
        readings = self.app.readings(cfg["identity"])
        latest = next((s for s in readings if not s["color"]), {})
        self.view = view = home.describe(c, cfg["queue"], latest.get("availability"), now)
        self.glyph.setPixmap(pixmap(view.icon, colors[view.tone], 48))
        self.state.setText(view.title)
        self.state.setToolTip(literal(c["evidence"]))
        self.note.setText(view.detail)
        self.primary.setVisible(bool(view.action))
        if view.action:
            self.primary.setText("&" + view.button)
            self.primary.setIcon(QIcon(pixmap(ACTION_ICONS[view.action],
                                              colors["on_accent" if view.emphasis else "fg"])))
            self.primary.setProperty("emphasis", view.emphasis)
            self.primary.style().unpolish(self.primary)
            self.primary.style().polish(self.primary)
        self.retry.setVisible(view.retry)
        self.snooze_button.setVisible(view.snooze)
        if c["state"] not in {"PRINTING", "SUBMITTING"}:
            self.follow.stop()
        elif not self.follow.isActive():
            self.follow.start()
        self.operating.setText(home.footer(latest.get("availability"), latest.get("at"), now))
        ink = [r for r in readings if r["color"]]
        for channel, (bar, caption) in self.tanks.items():
            r = next((x for x in ink if x["color"] == channel), {})
            value = r.get("value")
            stale = bool(r and (r["at"] != latest.get("at") or now - r["at"] > 86400
                                or latest.get("availability") in {"UNREACHABLE", "UNKNOWN"}))
            bar.setValue(round(value) if value is not None else 0)
            text = f"{COLORS[channel][0]} {value:g} %" if value is not None else f"{COLORS[channel][0]} —"
            if stale:
                text += "\ndesactualizada"
            elif value is not None and value <= 2:
                text += " · baja"
            caption.setText(text)
            caption.setToolTip(literal(" · ".join(filter(None, ["Estimación de la impresora", r.get("source"),
                                                                r.get("detail"), when(r.get("at"))]))))
        info = json.loads(latest.get("detail", "{}"))
        self.ink_status.setText("Lecturas de tinta" + (f" · Impresiones: {info['impressions']['total']}"
                                                       if "total" in info.get("impressions", {}) else ""))
        self.fill(self.ink_history, [(when(r["at"]), r["color"],
                                     f"{r['value']:g} {r['unit']}" if r["value"] is not None else
                                     r["detail"] or "Desconocida", r["source"]) for r in ink])
        self.fill(self.table, [(when(r["at"]), r["cycle"][:8], STATES.get(r["state"], r["state"]),
                                readable(r["evidence"])) for r in self.app.history()])

    @staticmethod
    def fill(table, rows):
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                item = QTableWidgetItem(value)
                item.setToolTip(literal(value))
                table.setItem(i, j, item)

    def primary_action(self):
        if self.view.action == "settings":
            self.tabs.setCurrentIndex(2)
            return
        if self.view.action == "check":
            self.work(self.sync)
            return
        c = self.app.status()
        confirm = c["state"] == "UNVERIFIED"
        text = (f"¿Verificaste en papel el patrón del ciclo {c['id'][:8]}?"
                if confirm else "¿Enviar una sola página a la impresora seleccionada?")
        if QMessageBox.question(self, "INK / 14", text) == QMessageBox.StandardButton.Yes:
            self.work(self.app.confirm if confirm else lambda: self.app.run(True, force=True))

    def retry_action(self):
        uid = self.app.status()["id"]
        if QMessageBox.question(self, "Autorizar reintento manual",
                                "¿Comprobaste que no salió la página? Luego podrás imprimir manualmente.") == QMessageBox.StandardButton.Yes:
            self.work(lambda: self.app.retry_unprinted(uid))

    def snooze(self):
        options = ["1 hora", "4 horas", "Hasta mañana", "3 días", "Fecha y hora personalizadas"]
        choice, ok = QInputDialog.getItem(self, "Posponer", "Volver a intentar en", options, 1, False)
        if not ok:
            return
        now = datetime.now(TZ)
        if choice in options[:2]:
            until = now + timedelta(hours=1 if choice == options[0] else 4)
        elif choice == options[2]:
            until = datetime.combine(now.date() + timedelta(days=1), time(self.app.settings()["start"]), TZ)
        elif choice == options[3]:
            until = now + timedelta(days=3)
        else:
            dialog = QDialog(self)
            dialog.setWindowTitle("Posponer · Hora de Bogotá")
            form = QVBoxLayout(dialog)
            edit = QDateTimeEdit(QDateTime.fromSecsSinceEpoch(int((now + timedelta(hours=1)).timestamp())))
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("dd/MM/yyyy HH:mm")
            form.addWidget(edit)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            form.addWidget(buttons)
            if not dialog.exec():
                return
            local = edit.dateTime().toPython()
            until = local.replace(tzinfo=TZ)
        self.work(lambda: self.app.snooze(until, choice))

    def preview(self):
        c, cfg = self.app.status(), self.app.settings()
        dialog = QDialog(self)
        dialog.setWindowTitle("Vista previa · No imprime")
        layout = QVBoxLayout(dialog)
        view = QSvgWidget()
        view.load(QByteArray(svg(cfg["paper"], cfg["size"], datetime.now(TZ).strftime("%d/%m/%Y"),
                                 c["id"]).encode()))
        view.setFixedSize(355, 502 if cfg["paper"] == "A4" else 460)
        layout.addWidget(view)
        layout.addWidget(action("&Cerrar", dialog.accept))
        dialog.exec()

    def closeEvent(self, event):
        self.pool.shutdown(wait=False)
        super().closeEvent(event)


def show(app, reminder=False):
    qt = QApplication([])
    qt.setApplicationName("INK / 14")
    qt.setWindowIcon(QIcon(str(Path(__file__).with_name("ink14.ico"))))
    qt.setStyle("Fusion")
    qt.setFont(QFont("Segoe UI", 10))
    apply_theme(qt, app.settings()["theme"] == "dark")
    if not reminder:
        window = Window(app)
        window.show()
    else:
        c = app.status()
        if c["state"] in {"SCHEDULED", "SNOOZED"} or (c["snoozed"] or 0) > app.now():
            return 0
        window = QWidget(flags=Qt.WindowType.Tool)
        window.setWindowTitle("INK / 14")
        window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        box = QVBoxLayout(window)
        box.setContentsMargins(17, 12, 17, 14)
        box.addWidget(QLabel("INK / 14   ·   " + STATES[c["state"]].upper()))
        message = ("Mantenimiento pendiente. Enciende tu HP Smart Tank 583 para continuar."
                   if c["state"] == "WAITING_FOR_PRINTER" else
                   "Abre la utilidad para revisar el ciclo de mantenimiento.")
        box.addWidget(QLabel(message))
        row = QHBoxLayout()

        def open_main():
            window.main = Window(app)
            window.main.show()
            window.hide()
        row.addWidget(action("&Abrir", open_main))
        row.addWidget(action("&Recordar más tarde", qt.quit))
        box.addLayout(row)
        window.adjustSize()
        area = qt.primaryScreen().availableGeometry()
        window.move(area.right() - window.width() - 18, area.bottom() - window.height() - 22)
        window.show()
        # A Tool window does not keep Qt's event loop alive after it closes.
        window.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, True)
        QTimer.singleShot(60_000, lambda: qt.quit() if window.isVisible() else None)
    return qt.exec()
