from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import importlib

import pytest


@pytest.fixture
def setup(tmp_path):
    m = importlib.import_module("ink14app.engine")
    now = [datetime(2026, 11, 27, tzinfo=timezone.utc)]
    class Printer:
        availability = "AVAILABLE"
        job = None
        sends = 0
        crash = False
        def probe(self):
            return self.availability
        def find(self, name, queue):
            return self.job
        def send(self, cycle, settings):
            self.sends += 1
            if self.crash:
                raise KeyboardInterrupt
            return 42
    printer = Printer()
    db = tmp_path / "db.sqlite"
    make = lambda: m.Engine(db, printer, lambda: now[0])
    return make(), printer, now, make


def test_due_boundary_and_missed_intervals(setup):
    app, printer, now, make = setup
    c = app.status()
    now[0] += timedelta(days=13)
    assert app.run(True)["state"] == "SCHEDULED"
    now[0] += timedelta(days=1)
    assert app.status()["state"] == "DUE"
    now[0] += timedelta(days=16)
    assert make().run(True)["state"] == "UNVERIFIED"
    assert make().status()["id"] == c["id"]
    assert make().run(True)["state"] == "UNVERIFIED"
    assert printer.sends == 1


@pytest.mark.parametrize("state", ["UNREACHABLE", "OFF", "UNKNOWN", "BLOCKED"])
def test_unavailable_does_not_queue(setup, state):
    app, p, now, _ = setup
    now[0] += timedelta(days=14)
    p.availability = state
    assert app.run(True)["state"] in {"WAITING_FOR_PRINTER", "WAITING_FOR_USER"}
    assert p.sends == 0


def test_sleeping_eligible_but_queue_not_physical_evidence(setup):
    app, p, now, _ = setup
    now[0] += timedelta(days=14)
    p.availability = "SLEEP"
    p.job = (42, "PRINTING")
    assert app.run(True)["state"] == "PRINTING"
    p.job = (42, "PRINTED")
    assert app.run(True)["state"] == "UNVERIFIED"
    assert app.confirm()["state"] == "SCHEDULED"
    assert app.status()["due"] == int((now[0] + timedelta(days=14)).timestamp())


def test_snooze_original_due_and_no_probe(setup):
    app, p, now, _ = setup
    now[0] += timedelta(days=14)
    c = app.status()
    app.snooze(now[0] + timedelta(hours=4), "sin papel")
    assert app.run(True)["state"] == "SNOOZED"
    now[0] += timedelta(hours=4)
    assert app.status()["due"] == c["due"]
    assert app.run(True)["state"] == "UNVERIFIED"


def test_concurrent_instances_only_send_once(setup):
    app, printer, now, make = setup
    now[0] += timedelta(days=15)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: make().run(True), range(8)))
    assert printer.sends == 1


def test_crash_requires_reconciliation_and_visual_confirmation(setup):
    app, p, now, make = setup
    now[0] += timedelta(days=14)
    p.crash = True
    with pytest.raises(KeyboardInterrupt):
        app.run(True)
    p.job = (42, "PAUSED")
    assert make().run(True)["state"] == "PRINTING"
    p.job = None
    assert make().run(True)["state"] == "UNVERIFIED"
    assert p.sends == 1
    assert make().confirm()["last_ok"] == int(now[0].timestamp())


def test_assisted_never_submits(setup):
    app, p, now, _ = setup
    now[0] += timedelta(days=14)
    assert app.run(False)["state"] == "WAITING_FOR_USER"
    assert p.sends == 0


def test_clock_backwards_does_not_release_ambiguous_job(setup):
    app, p, now, _ = setup
    now[0] += timedelta(days=14)
    app.run(True)
    now[0] -= timedelta(days=1)
    assert app.run(True)["state"] == "UNVERIFIED"
    assert p.sends == 1


def test_user_release_never_retries_automatically(setup):
    app, p, now, _ = setup
    now[0] += timedelta(days=14)
    app.configure(mode="automatic")
    c = app.run(periodic=True)
    app.retry_unprinted(c["id"])
    assert app.run(periodic=True)["state"] == "WAITING_FOR_USER"
    assert p.sends == 1
    app.run(True)
    assert p.sends == 2


def test_migrate_v1_preserves_cycle_and_preferences(setup):
    app, _, _, make = setup
    app.configure(interval=21)
    old = app.status()
    with app.db() as db:
        db.execute("DROP TABLE telemetry")
        db.execute("PRAGMA user_version=1")
    reopened = make()
    assert reopened.settings()["interval"] == 21
    assert reopened.status() == old
    assert reopened.readings("test") == []


def test_offline_reading_preserves_last_value(setup):
    app, _, now, _ = setup
    from ink14app.telemetry import Reading
    app.record("test", "AVAILABLE", [Reading("K", 53, "%", "IPPS", "estimated")], {})
    now[0] += timedelta(hours=1)
    app.record("test", "UNREACHABLE", [], {"error": "timeout"})
    rows = app.readings("test")
    assert rows[0]["availability"] == "UNREACHABLE"
    assert next(r for r in rows if r["color"] == "K")["value"] == 53


def test_window_follows_a_queued_job_until_it_asks_for_confirmation(setup, monkeypatch):
    import time
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    gui = importlib.import_module("ink14app.gui")
    app, printer, now, make = setup
    printer.job = (42, "PRINTING")
    printer.probe = lambda full=False: "AVAILABLE"
    app.update(app.status(), "PRINTING", "Cola: PRINTING", queue="synthetic")
    monkeypatch.setattr(gui, "queues", lambda: [])
    qt = QApplication.instance() or QApplication([])
    window = gui.Window(app)

    def wait_until(condition):
        deadline = time.monotonic() + 10
        while not condition():
            assert time.monotonic() < deadline, f"la ventana sigue en {window.state.text()!r}"
            qt.processEvents()
            time.sleep(.02)

    wait_until(lambda: window.future is not None)
    wait_until(lambda: window.future is None)
    assert window.state.text() == "Imprimiendo…"
    printer.job = None  # Windows terminó con el trabajo después de la primera consulta.
    wait_until(lambda: window.primary.text() == "&Sí, salió")
    assert app.status()["confirmed"] is None and printer.sends == 0
    window.close()


def test_window_tooltips_show_outside_text_literally(setup, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QTextDocument
    from PySide6.QtWidgets import QApplication
    gui = importlib.import_module("ink14app.gui")
    Reading = importlib.import_module("ink14app.telemetry").Reading
    app, printer, now, make = setup
    markup = '<img src="x">'
    app.update(app.status(), "WAITING_FOR_PRINTER", markup)
    app.record("synthetic", "AVAILABLE", [Reading("K", 50, "%", markup, "estimated", markup)], {})
    app.configure(identity="synthetic")
    monkeypatch.setattr(gui, "queues", lambda: [])
    qt = QApplication.instance() or QApplication([])
    window = gui.Window(app)
    evidence = next(window.table.item(row, 3) for row in range(window.table.rowCount())
                    if window.table.item(row, 3).text() == markup)
    for tip in (window.state.toolTip(), window.tanks["K"][1].toolTip(), evidence.toolTip()):
        shown = QTextDocument()
        shown.setHtml(tip)
        assert "<img" not in tip and markup in shown.toPlainText()
    window.close()
