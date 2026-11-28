"""Durable cycle state. No OS printing or GUI imports."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import msvcrt
import sqlite3
import time
import uuid

DEFAULTS = dict(queue="", uri="", identity="", pin="", interval=14, mode="assisted",
                enabled=True, paper="A4", size="small", theme="dark", start=8, end=21,
                periodic_ink=False)
PENDING = {"SUBMITTING", "PRINTING", "UNVERIFIED"}


class Engine:
    def __init__(self, path, printer=None, clock=lambda: datetime.now(timezone.utc)):
        self.path, self.printer, self.clock = path, printer, clock
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > 2:
                raise ValueError("Base de datos creada por una versión más reciente.")
            if version == 0:
                db.execute("""CREATE TABLE cycle(id TEXT PRIMARY KEY, due INTEGER NOT NULL,
                    state TEXT NOT NULL, snoozed INTEGER, reason TEXT, attempts INTEGER NOT NULL DEFAULT 0,
                    job TEXT UNIQUE NOT NULL, job_id INTEGER, queue TEXT, evidence TEXT,
                    confirmed INTEGER)""")
                db.execute("CREATE UNIQUE INDEX one_active ON cycle((1)) WHERE confirmed IS NULL")
                db.execute("CREATE TABLE prefs(key TEXT PRIMARY KEY, value TEXT)")
                db.execute("CREATE TABLE history(at INTEGER, cycle TEXT, state TEXT, evidence TEXT)")
            if version < 2:
                db.execute("""CREATE TABLE telemetry(at INTEGER, device TEXT, color TEXT,
                    value REAL, unit TEXT, source TEXT, kind TEXT, availability TEXT,
                    detail TEXT)""")
                db.execute("PRAGMA user_version=2")
            if not db.execute("SELECT 1 FROM cycle LIMIT 1").fetchone():
                self.create(db, self.now())

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def lock(self, wait=False):
        # Byte-range lock is released by Windows if the process dies.
        with self.path.with_suffix(".lock").open("a+b") as file:
            for attempt in range(100 if wait else 1):
                try:
                    file.seek(0)
                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if wait:
                        time.sleep(.05)
            else:
                yield False
                return
            try:
                yield True
            finally:
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)

    def now(self):
        return int(self.clock().timestamp())

    def settings(self, db=None):
        if db is None:
            with self.db() as conn:
                return self.settings(conn)
        return DEFAULTS | {r[0]: json.loads(r[1]) for r in db.execute("SELECT * FROM prefs")}

    def configure(self, **values):
        if not values.keys() <= DEFAULTS.keys():
            raise ValueError("Preferencia desconocida.")
        if "interval" in values and not 1 <= values["interval"] <= 365:
            raise ValueError("Intervalo fuera de rango.")
        for key, choices in (("mode", {"assisted", "automatic", "manual"}),
                             ("paper", {"A4", "Letter"}), ("size", {"small", "medium"}),
                             ("theme", {"light", "dark"})):
            if key in values and values[key] not in choices:
                raise ValueError(f"Valor no válido: {key}")
        for key in ("start", "end"):
            if key in values and not 0 <= values[key] <= 23:
                raise ValueError("Hora fuera de rango.")
        with self.lock(wait=True) as locked:
            if not locked:
                raise RuntimeError("Otra comprobación está en curso.")
            with self.db() as db:
                db.executemany("INSERT OR REPLACE INTO prefs VALUES (?,?)",
                               [(k, json.dumps(v)) for k, v in values.items()])
                # Keep a pending cycle's original due date. Recalculate only future cycles.
                if "interval" in values:
                    db.execute("""UPDATE cycle AS active SET due=due+?-86400*COALESCE(
                        (SELECT json_extract(evidence,'$.interval') FROM history
                        WHERE cycle=active.id AND state='SCHEDULED' ORDER BY rowid DESC LIMIT 1),14)
                        WHERE state='SCHEDULED' AND confirmed IS NULL AND due>?""",
                               (values["interval"] * 86400, self.now()))
                    row = db.execute("SELECT id FROM cycle WHERE state='SCHEDULED' AND due>?",
                                     (self.now(),)).fetchone()
                    if row:
                        self.event(db, row[0], "SCHEDULED", json.dumps({"interval": values["interval"]}))

    def event(self, db, cycle, state, evidence):
        db.execute("INSERT INTO history VALUES (?,?,?,?)", (self.now(), cycle, state, evidence))

    def create(self, db, base):
        interval = self.settings(db)["interval"]
        uid = uuid.uuid4().hex
        db.execute("INSERT INTO cycle(id,due,state,job) VALUES (?,?,?,?)",
                   (uid, base + interval * 86400, "SCHEDULED", f"INK14-{uid}"))
        self.event(db, uid, "SCHEDULED", json.dumps({"interval": interval}))

    def status(self):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM cycle WHERE confirmed IS NULL").fetchone()
            last = db.execute("SELECT MAX(confirmed) FROM cycle").fetchone()[0]
            if not row:
                self.create(db, last if last is not None else self.now())
                row = db.execute("SELECT * FROM cycle WHERE confirmed IS NULL").fetchone()
            c = dict(row, last_ok=last)
            state = c["state"]
            if state == "SNOOZED" and self.now() >= c["snoozed"]:
                state = "DUE"
            elif state == "SCHEDULED" and self.now() >= c["due"]:
                state = "DUE"
            if state != c["state"]:
                self.transition(db, c, state)
            return c

    def transition(self, db, c, state, evidence=None, **fields):
        if state != c["state"] or evidence != c["evidence"] or fields:
            fields.update(state=state, evidence=evidence)
            db.execute("UPDATE cycle SET " + ",".join(f"{k}=?" for k in fields) + " WHERE id=?",
                       (*fields.values(), c["id"]))
            self.event(db, c["id"], state, evidence)
            c.update(fields)
        return c

    def update(self, c, state, evidence=None, **fields):
        with self.db() as db:
            return self.transition(db, c, state, evidence, **fields)

    def snooze(self, until, reason):
        with self.lock(wait=True) as locked:
            if not locked:
                raise RuntimeError("Otra comprobación está en curso.")
            c = self.status()
            stamp = int(until.timestamp())
            if c["state"] == "SCHEDULED" or stamp <= self.now():
                raise ValueError("Solo se puede posponer un ciclo vencido a una hora futura.")
            if c["state"] in PENDING:
                return self.update(c, c["state"], c["evidence"], snoozed=stamp, reason=reason)
            return self.update(c, "SNOOZED", reason, snoozed=stamp, reason=reason)

    def reconcile(self, c):
        try:
            job = self.printer.find(c["job"], c["queue"])
        except (OSError, RuntimeError) as exc:
            return self.update(c, "UNVERIFIED", f"No se pudo leer la cola: {exc}")
        if job:
            job_id, flags = job
            state = "UNVERIFIED" if flags in {"PRINTED", "CANCELLED"} else "PRINTING"
            return self.update(c, state, f"Cola: {flags}", **(
                {"job_id": job_id} if c["job_id"] != job_id else {}))
        evidence = c["evidence"] if c["state"] == "UNVERIFIED" and c["evidence"] else (
            "Trabajo ausente de la cola; no demuestra que se imprimió ni que no se imprimió.")
        return self.update(c, "UNVERIFIED", evidence)

    def run(self, allow_send=False, *, periodic=False, force=False):
        with self.lock() as locked:
            c = self.status()
            if not locked:
                return c
            cfg = self.settings()
            if periodic and (not cfg["enabled"] or cfg["mode"] == "manual"):
                return c
            if c["state"] in PENDING:
                return self.reconcile(c)
            if not force and c["state"] in {"SCHEDULED", "SNOOZED"}:
                return c
            if periodic:
                allow_send = cfg["mode"] == "automatic"
                if c["attempts"] and c["state"] == "WAITING_FOR_USER":
                    return c
            try:
                available = self.printer.probe()
            except (OSError, RuntimeError) as exc:
                return self.update(c, "WAITING_FOR_PRINTER", f"Error de comprobación: {exc}")
            if available not in {"AVAILABLE", "SLEEP"}:
                return self.update(c, "WAITING_FOR_USER" if available == "BLOCKED" else
                                   "WAITING_FOR_PRINTER", available)
            if not allow_send:
                return self.update(c, "WAITING_FOR_USER", "Impresora accesible; falta autorización.")
            try:
                existing = self.printer.find(c["job"], cfg["queue"])
            except (OSError, RuntimeError) as exc:
                return self.update(c, "FAILED", f"No se pudo inspeccionar la cola: {exc}")
            if existing:
                self.update(c, "SUBMITTING", "Trabajo preexistente", queue=cfg["queue"])
                return self.reconcile(c)
            # Commit before touching GDI. Any failure after this point is ambiguous.
            self.update(c, "SUBMITTING", "Intención de envío persistida", queue=cfg["queue"],
                        attempts=c["attempts"] + 1)
            try:
                job_id = self.printer.send(c, cfg)
            except (OSError, RuntimeError) as exc:
                return self.update(c, "UNVERIFIED", f"Error durante el envío: {exc}")
            self.update(c, "PRINTING", "Aceptado por GDI; salida no confirmada", job_id=job_id)
            return self.reconcile(c)

    def confirm(self):
        with self.lock(wait=True) as locked:
            if not locked:
                raise RuntimeError("Otra comprobación está en curso.")
            c = self.status()
            if c["state"] not in PENDING or self.reconcile(c)["state"] != "UNVERIFIED":
                raise ValueError("No hay un envío sin verificar que se pueda confirmar.")
            with self.db() as db:
                now = self.now()
                self.transition(db, c, "COMPLETED", "El usuario verificó la página", confirmed=now)
                self.create(db, now)
            return self.status()

    def retry_unprinted(self, expected_id):
        with self.lock(wait=True) as locked:
            if not locked:
                raise RuntimeError("Otra comprobación está en curso.")
            c = self.status()
            if c["id"] != expected_id or c["state"] not in PENDING:
                raise ValueError("El ciclo no está pendiente de verificación.")
            if self.printer.find(c["job"], c["queue"]) is not None:
                raise ValueError("El trabajo sigue en la cola. No se habilitó otro envío.")
            return self.update(c, "WAITING_FOR_USER", "El usuario verificó que no salió la página",
                               job_id=None, snoozed=None)

    def history(self):
        with self.db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM history ORDER BY rowid DESC LIMIT 250")]

    def record(self, device, availability, rows, detail):
        with self.db() as db:
            stamp = self.now()
            db.execute("INSERT INTO telemetry VALUES (?,?,?,?,?,?,?,?,?)",
                       (stamp, device, "", None, None, "", "unknown", availability,
                        json.dumps(detail, ensure_ascii=False)))
            db.executemany("INSERT INTO telemetry VALUES (?,?,?,?,?,?,?,?,?)", [
                (stamp, device, r.color, r.value, r.unit, r.source, r.kind, availability, r.detail)
                for r in rows])

    def readings(self, device):
        with self.db() as db:
            latest = db.execute("""SELECT * FROM telemetry WHERE device=? AND color=''
                ORDER BY rowid DESC LIMIT 1""", (device,)).fetchone()
            ink = [dict(r) for r in db.execute("""SELECT * FROM telemetry WHERE device=? AND color<>''
                ORDER BY rowid DESC LIMIT 250""", (device,))]
            return ([dict(latest)] if latest else []) + ink

    def remind(self, c, local_hour):
        cfg = self.settings()
        start, end = cfg["start"], cfg["end"]
        inside = start <= local_hour < end if start < end else local_hour >= start or local_hour < end
        if (not cfg["enabled"] or cfg["mode"] == "manual" or not inside
                or c["state"] in {"SCHEDULED", "SNOOZED", "PRINTING", "SUBMITTING"}
                or (c["snoozed"] or 0) > self.now()):
            return False
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            last = db.execute("SELECT MAX(at) FROM history WHERE cycle=? AND state='REMINDER'",
                              (c["id"],)).fetchone()[0]
            if last is not None and self.now() - last < 12 * 3600:
                return False
            self.event(db, c["id"], "REMINDER", c["state"])
            return True
