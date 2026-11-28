"""Entrypoint for console, shortcuts and the scheduled task."""
import argparse
from datetime import datetime, timedelta
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

from .engine import Engine
from .pattern import svg
from .windows import Printer, discover, print_page, queues

TZ = ZoneInfo("America/Bogota")
LOG = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
TASK = "INK14-Maintenance"
TEST_INSTANCE = re.fullmatch(r"INK14-Test-([0-9a-f]{32})", ROOT.parent.name)
if TEST_INSTANCE:
    TASK = ROOT.parent.name


def data_dir():
    if TEST_INSTANCE:
        return ROOT.parent / "data"
    return Path(os.environ["LOCALAPPDATA"]) / "INK14" / "data"


def make_app():
    app = Engine(data_dir() / "ink14.sqlite3")
    app.printer = Printer(app)
    return app


def task_action(verb):
    instance = [TEST_INSTANCE[1]] if TEST_INSTANCE else []
    return subprocess.run(["powershell.exe", "-NoProfile", "-File", str(ROOT / "task.ps1"),
                           verb, str(Path(sys.executable).with_name("pythonw.exe")), *instance],
                          capture_output=True, text=True, errors="replace",
                          creationflags=subprocess.CREATE_NO_WINDOW)


def report(value):
    if sys.stdout:
        print(json.dumps(value, ensure_ascii=False, default=str, indent=2))


def preview(app, path):
    c, cfg = app.status(), app.settings()
    path.write_text(svg(cfg["paper"], cfg["size"], datetime.now(TZ).strftime("%d/%m/%Y"),
                        c["id"]), encoding="utf-8")
    return path


def parse():
    parser = argparse.ArgumentParser(prog="ink14")
    sub = parser.add_subparsers(dest="cmd")
    for cmd in ("check", "status", "doctor", "discover", "install-task", "uninstall-task", "gui",
                "reminder", "confirm"):
        sub.add_parser(cmd)
    p = sub.add_parser("print")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--output", type=Path)
    p.add_argument("--yes", action="store_true", help="Autorizar una página física")
    s = sub.add_parser("snooze")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--hours", type=float)
    g.add_argument("--until", type=datetime.fromisoformat)
    s.add_argument("--reason", default="Solicitud del usuario")
    d = sub.add_parser("enroll")
    for field in ("queue", "uri", "identity", "pin"):
        d.add_argument("--" + field, required=True)
    return parser.parse_args()


def main():
    args = parse()
    data = data_dir()
    data.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, handlers=[RotatingFileHandler(
        data / "ink14.log", maxBytes=256_000, backupCount=3, encoding="utf-8")],
        format="%(asctime)s %(levelname)s %(message)s")
    try:
        return dispatch(args, make_app(), data)
    except Exception as exc:
        LOG.exception("Error en %s", args.cmd)
        if sys.stderr:
            print(str(exc), file=sys.stderr)
        return 1


def dispatch(args, app, data):
    cmd = args.cmd or "gui"
    if cmd in {"gui", "reminder"}:
        from .gui import show
        return show(app, cmd == "reminder")
    if cmd == "enroll":
        from .telemetry import local_uri, query_ipp
        if TEST_INSTANCE:
            raise ValueError("La instancia de prueba no admite vinculación de impresoras.")
        if args.queue not in queues() or not re.fullmatch("[a-f0-9]{64}", args.pin):
            raise ValueError("Cola o huella SHA-256 no válida.")
        if local_uri(args.uri).scheme != "ipps":
            raise ValueError("La inscripción de esta impresora requiere IPPS.")
        if query_ipp(args.uri, args.pin).get("printer-uuid") != [args.identity]:
            raise ValueError("La identidad IPP no coincide.")
        candidate = discover(args.queue)
        if not candidate or "urn:uuid:" + candidate["uuid"] != args.identity:
            raise ValueError("La identidad IPP no coincide con la cola detectada en Windows.")
        app.configure(queue=args.queue, uri=args.uri, identity=args.identity, pin=args.pin)
    elif cmd == "check":
        c = app.run(periodic=True)
        cfg = app.settings()
        if c["state"] == "SCHEDULED" and cfg["periodic_ink"] and cfg["enabled"] and cfg["mode"] != "manual":
            with app.lock() as locked:
                if locked:
                    app.printer.probe(full=True)
        if app.remind(c, datetime.now(TZ).hour):
            # Detached compact window; Pythonw exits immediately when it closes.
            subprocess.Popen([str(Path(sys.executable).with_name("pythonw.exe")),
                              str(ROOT / "launch.pyw"), "reminder"], cwd=ROOT,
                             creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS)
        report(c)
    elif cmd == "status":
        report(app.status())
    elif cmd == "discover":
        report({q: discover(q) for q in queues() if q.casefold().startswith("hp smart tank")})
    elif cmd == "doctor":
        cfg = app.settings()
        details = {"instalacion": str(ROOT), "datos": str(data), "python": sys.version,
                   "dependencias": {name: __import__("importlib.metadata", fromlist=["version"]).version(name)
                                    for name in ("PySide6-Essentials", "pywin32", "pysnmp", "tzdata")},
                   "cola": cfg["queue"], "colas": queues(), "estado": app.status()["state"]}
        with app.lock(wait=True) as locked:
            if not locked:
                raise RuntimeError("Otra comprobación está en curso.")
            details["disponibilidad"] = app.printer.probe(full=True)
        if cfg["queue"] in details["colas"]:
            details["controlador"] = app.printer.capabilities(cfg)
            try:
                details["gdi_sin_imprimir"] = print_page(app.status(), cfg, preflight=True)
            except Exception as exc:
                details["gdi_sin_imprimir"] = {"error": str(exc)}
        samples = app.readings(cfg["identity"])
        details["dispositivo"] = next((json.loads(x["detail"]) for x in samples if not x["color"]), {})
        details["telemetria"] = [x for x in samples[:12] if x["color"]]
        task = subprocess.run(["schtasks.exe", "/Query", "/TN", TASK], capture_output=True,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        details["tarea_registrada"] = task.returncode == 0
        report(details)
    elif cmd == "print":
        if args.dry_run:
            report({"vista_previa": str(preview(app, args.output or data / "patron.svg"))})
        elif not args.yes:
            raise ValueError("Usa --yes para autorizar una página física, o --dry-run para una vista previa.")
        else:
            report(app.run(True, force=True))
    elif cmd == "snooze":
        until = args.until or datetime.now(TZ) + timedelta(hours=args.hours)
        report(app.snooze(until if until.tzinfo else until.replace(tzinfo=TZ), args.reason))
    elif cmd == "confirm":
        report(app.confirm())
    elif cmd in {"install-task", "uninstall-task"}:
        result = task_action("register" if cmd == "install-task" else "remove")
        if result.returncode:
            raise RuntimeError(result.stderr or result.stdout)
        report({"tarea": TASK, "registrada": cmd == "install-task"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
