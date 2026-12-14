"""Spanish desktop UI. Printer and database work run outside the GUI thread."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
import json
from math import ceil
from pathlib import Path

from PySide6.QtCore import QByteArray, QDateTime, Qt, QTimer
from PySide6.QtGui import QFont, QIcon, QPalette, QColor
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox,
    QFormLayout, QFrame, QHBoxLayout, QInputDialog, QLabel, QMainWindow,
    QMessageBox, QProgressBar, QPushButton, QSpinBox, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from .cli import TZ
from .pattern import svg
from .windows import queues

STATES = dict(SCHEDULED="Programado", DUE="Vencido", WAITING_FOR_PRINTER="Impresora inaccesible",
              WAITING_FOR_USER="Requiere intervención", SNOOZED="Pospuesto",
              SUBMITTING="Enviando", PRINTING="En cola", UNVERIFIED="Por verificar",
              COMPLETED="Confirmado", FAILED="Error", REMINDER="Recordatorio")
OPERATING = dict(AVAILABLE="Accesible", SLEEP="En suspensión (informado)",
                 BLOCKED="Requiere atención", UNREACHABLE="Sin respuesta",
                 OFF="Apagada (observada)", UNKNOWN="Desconocida")
COLORS = {"K": ("Negro", "#8c8d91"), "C": ("Cian", "#00aeba"),
          "M": ("Magenta", "#d74d84"), "Y": ("Amarillo", "#c19b21")}


def when(value):
    return datetime.fromtimestamp(value, TZ).strftime("%d/%m/%Y · %H:%M") if value else "—"


def action(text, fn):
    b = QPushButton(text)
    b.clicked.connect(fn)
    return b


def apply_theme(app, dark):
    bg, fg, line, panel = ("#171818", "#f1eee5", "#60615f", "#262727") if dark else (
        "#f5f2e9", "#252623", "#777873", "#ffffff")
    palette = QPalette()
    for role, color in [(QPalette.ColorRole.Window, bg), (QPalette.ColorRole.WindowText, fg),
                        (QPalette.ColorRole.Base, panel), (QPalette.ColorRole.Text, fg),
                        (QPalette.ColorRole.ButtonText, fg), (QPalette.ColorRole.Button, panel),
                        (QPalette.ColorRole.Highlight, "#00777e"),
                        (QPalette.ColorRole.HighlightedText, "#ffffff")]:
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(f"""
        QWidget {{ color: {fg}; }} QToolTip {{ background:{panel}; color:{fg}; }}
        QPushButton {{ background: {panel}; border: 1px solid {line}; padding: 7px 11px; }}
        QPushButton:focus, QComboBox:focus, QSpinBox:focus {{ border: 2px solid #00aeba; }}
        QPushButton:disabled {{ color: #888888; }}
        QPushButton#primary {{ background: #006a72; color: white; border-color: #008b95; }}
        QTabBar::tab {{ padding: 9px 16px; border-bottom: 1px solid {line}; }}
        QTabBar::tab:selected {{ border-bottom: 3px solid #00aeba; }}
        QTabWidget::pane {{ border: 0; margin-top: 10px; }}
        QFrame#rule {{ background: {line}; max-height: 1px; }}
        QProgressBar {{ border: 1px solid {line}; background: {panel}; }}
        QProgressBar::chunk {{ background: #00777e; }}
    """)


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
        self.resize(820, 610)
        self.setMinimumSize(710, 570)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(30, 20, 30, 16)
        header = QHBoxLayout()
        name = QLabel("INK / 14")
        name.setFont(QFont("Segoe UI", 20, QFont.Weight.DemiBold))
        header.addWidget(name)
        header.addStretch()
        header.addWidget(QLabel("MANTENIMIENTO   /   IMPRESIÓN"))
        layout.addLayout(header)
        line = QFrame(objectName="rule")
        line.setFixedHeight(1)
        layout.addWidget(line)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.main_tab()
        self.ink_tab()
        self.history_tab()
        self.config_tab()
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.render()
        QTimer.singleShot(0, lambda: self.work(self.sync))

    def panel(self, title):
        page = QWidget()
        l = QVBoxLayout(page)
        self.tabs.addTab(page, title)
        return l

    def main_tab(self):
        box = self.panel("&Ciclo")
        row = QHBoxLayout()
        time_box = QVBoxLayout()
        self.days = QLabel()
        self.days.setFont(QFont("Consolas", 52))
        time_box.addWidget(QLabel("RESTANTES PARA MANTENIMIENTO"))
        time_box.addWidget(self.days)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setAccessibleName("Progreso del intervalo")
        time_box.addWidget(self.progress)
        row.addLayout(time_box, 3)
        details = QFormLayout()
        self.state, self.operating, self.last, self.next = (QLabel() for _ in range(4))
        for label, widget in (("Ciclo", self.state), ("Impresora", self.operating),
                              ("Último confirmado", self.last), ("Vencimiento", self.next)):
            details.addRow(label, widget)
        row.addLayout(details, 4)
        box.addLayout(row)
        box.addSpacing(15)
        self.note = QLabel()
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        self.note.setMinimumHeight(58)
        box.addWidget(self.note)
        row = QHBoxLayout()
        self.primary = action("&Imprimir ahora", self.primary_action)
        self.primary.setObjectName("primary")
        row.addWidget(self.primary)
        row.addWidget(action("Compro&bar disponibilidad", lambda: self.work(self.sync)))
        self.snooze_button = action("&Posponer", self.snooze)
        row.addWidget(self.snooze_button)
        row.addStretch()
        box.addLayout(row)
        self.retry = action("No salió la página…", self.retry_action)
        box.addWidget(self.retry, alignment=Qt.AlignmentFlag.AlignLeft)
        box.addWidget(action("&Vista previa", self.preview), alignment=Qt.AlignmentFlag.AlignLeft)
        box.addStretch()

    def ink_tab(self):
        box = self.panel("&Tinta")
        box.addWidget(QLabel("DEPÓSITOS   /   LECTURAS ESTIMADAS DEL DISPOSITIVO"))
        tank_row = QHBoxLayout()
        self.tanks = {}
        for channel, (color, hexcolor) in COLORS.items():
            col = QVBoxLayout()
            label = QLabel(f"{channel} · {color}")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            bar = QProgressBar(orientation=Qt.Orientation.Vertical, textVisible=False)
            bar.setFixedSize(41, 140)
            bar.setAccessibleName(f"Estimación de tinta {color}")
            bar.setStyleSheet(f"QProgressBar::chunk {{ background: {hexcolor}; }}")
            value = QLabel("—")
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.addWidget(label)
            col.addWidget(bar, alignment=Qt.AlignmentFlag.AlignCenter)
            col.addWidget(value)
            tank_row.addLayout(col, 1)
            self.tanks[channel] = bar, value
        box.addLayout(tank_row)
        self.ink_status = QLabel()
        self.ink_status.setWordWrap(True)
        box.addWidget(self.ink_status)
        box.addWidget(action("&Actualizar lecturas", lambda: self.work(self.sync)),
                      alignment=Qt.AlignmentFlag.AlignLeft)
        self.ink_history = QTableWidget(0, 4)
        self.ink_history.setHorizontalHeaderLabels(["Fecha", "Canal", "Lectura", "Fuente"])
        self.ink_history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.ink_history.horizontalHeader().setStretchLastSection(True)
        box.addWidget(self.ink_history, 1)

    def history_tab(self):
        box = self.panel("&Historial")
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Fecha", "Ciclo", "Estado", "Evidencia"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 155)
        self.table.setColumnWidth(2, 165)
        box.addWidget(self.table)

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
        apply_theme(QApplication.instance(), cfg["theme"] == "dark")
        remaining = max(0, c["due"] - self.app.now())
        self.days.setText(f"{ceil(remaining / 86400):02d} días")
        self.progress.setValue(max(0, round(100 * (1 - remaining / (cfg["interval"] * 86400)))))
        readings = self.app.readings(cfg["identity"])
        latest = next((s for s in readings if not s["color"]), {})
        self.operating.setText(OPERATING.get(latest.get("availability"), "Desconocida"))
        self.state.setText(STATES[c["state"]])
        self.last.setText(when(c["last_ok"]))
        self.next.setText(when(c["due"]))
        note = c["evidence"] or ""
        if c["state"] == "WAITING_FOR_PRINTER":
            note = "Mantenimiento pendiente. Enciende tu HP Smart Tank 583 para continuar."
        if c["state"] == "UNVERIFIED":
            note = "Verifica la página física y su código antes de cerrar el ciclo. " + note
        if c["snoozed"] and c["snoozed"] > self.app.now():
            note += " · Reanudar: " + when(c["snoozed"])
        self.note.setText(note)
        if c["state"] not in {"PRINTING", "SUBMITTING"}:
            self.follow.stop()
        elif not self.follow.isActive():
            self.follow.start()
        self.retry.setVisible(c["state"] == "UNVERIFIED")
        self.primary.setText("&Confirmar página" if c["state"] == "UNVERIFIED" else "&Imprimir ahora")
        self.primary.setEnabled(c["state"] not in {"SUBMITTING", "PRINTING"} and bool(cfg["queue"]))
        self.snooze_button.setEnabled(c["state"] != "SCHEDULED")
        alerts = []
        ink = [r for r in readings if r["color"]]
        for channel, (bar, label) in self.tanks.items():
            r = next((x for x in ink if x["color"] == channel), {})
            value = r.get("value")
            stale = bool(r and (r["at"] != latest.get("at") or self.app.now() - r["at"] > 86400
                                or latest.get("availability") in {"UNREACHABLE", "UNKNOWN"}))
            bar.setValue(round(value) if value is not None else 0)
            text = f"{value:g} % · {r['source']}" if value is not None else r.get("detail") or "Sin dato"
            label.setText(text + ("\nDesactualizada" if stale else ""))
            label.setToolTip(when(r.get("at")))
            if value is not None and not stale and value <= 2:
                alerts.append(COLORS[channel][0])
        info = json.loads(latest.get("detail", "{}"))
        # Keep printer-provided strings as plain text, not Qt rich text.
        self.ink_status.setTextFormat(Qt.TextFormat.PlainText)
        self.ink_status.setText("Última comprobación: " + when(latest.get("at")) +
                                (" · Nivel bajo: " + ", ".join(alerts) if alerts else "") +
                                (f" · Impresiones: {info['impressions']['total']}"
                                 if "total" in info.get("impressions", {}) else ""))
        self.fill(self.ink_history, [(when(r["at"]), r["color"],
                                     f"{r['value']:g} {r['unit']}" if r["value"] is not None else
                                     r["detail"] or "Desconocida", r["source"]) for r in ink])
        self.fill(self.table, [(when(r["at"]), r["cycle"][:8], STATES.get(r["state"], r["state"]),
                                r["evidence"] or "") for r in self.app.history()])

    @staticmethod
    def fill(table, rows):
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                table.setItem(i, j, QTableWidgetItem(value))

    def primary_action(self):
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
