"""Windows spooler/GDI and the enrolled printer's read-only interfaces."""
import asyncio
from contextlib import contextmanager
from datetime import datetime
import http.client
import json
import os
import re
import subprocess
import time
from xml.etree.ElementTree import ParseError
from zoneinfo import ZoneInfo

from . import pattern, telemetry

def queues():
    import win32print as w
    return [p["pPrinterName"] for p in w.EnumPrinters(
        w.PRINTER_ENUM_LOCAL | w.PRINTER_ENUM_CONNECTIONS, None, 2)]


def match_pnp(queue, devices):
    def key(name):
        return re.sub(r"\[(?:HP)?([A-F0-9]{6})\]$", r"[\1]", name.strip(), flags=re.I).casefold()
    if not queue.casefold().startswith("hp smart tank"):
        return None
    matches = {d["uuid"]: d for d in devices if key(d["name"]) == key(queue)}
    return next(iter(matches.values())) if len(matches) == 1 else None


def endpoint(uris):
    # Windows may register the printer's IPPS service only as https://host:631/ipp/...
    secure = [u for u in uris if u.startswith("ipps://")]
    secure += ["ipps://" + u[8:] for u in uris if re.match(r"https://[^/]+:631/ipp/", u)]
    return next(iter(secure + [u for u in uris if u.startswith("ipp://")]), None)


def discover(queue):
    script = r"""
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$items = @(Get-PnpDevice -PresentOnly | Where-Object InstanceId -Like 'SWD\IPP\*' | ForEach-Object {
    $uris = @(Get-PnpDeviceProperty -InstanceId $_.InstanceId -ErrorAction SilentlyContinue |
      Where-Object { $_.Data -is [string] -and $_.Data -match '^(ipps?|https)://' } |
      Select-Object -ExpandProperty Data)
    if ($uris) {
        @{name=$_.FriendlyName; uuid=($_.InstanceId.Split('\')[-1].ToLower()); uris=$uris}
    }
})
ConvertTo-Json -Compress -InputObject $items
"""
    powershell = os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, encoding="utf-8", errors="replace", timeout=12,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or not result.stdout.strip():
        return None
    devices = [{"name": d["name"], "uuid": d["uuid"], "uri": uri}
               for d in json.loads(result.stdout) if (uri := endpoint(d["uris"]))]
    return match_pnp(queue, devices)


@contextmanager
def opened(name):
    import pywintypes
    import win32print
    try:
        handle = win32print.OpenPrinter(name)
        try:
            yield handle
        finally:
            win32print.ClosePrinter(handle)
    except pywintypes.error as exc:
        raise RuntimeError(str(exc)) from exc


class Printer:
    def __init__(self, engine):
        self.engine = engine

    def probe(self, full=False):
        cfg = self.engine.settings()
        uri, identity, pin = cfg["uri"], cfg["identity"], cfg["pin"]
        rows, info, result = [], {}, "UNKNOWN"
        if not uri or not identity:
            return result
        failures = (OSError, ValueError, http.client.HTTPException, ParseError)
        try:
            u = telemetry.local_uri(uri)
            try:
                a = telemetry.query_ipp(uri, pin)
            except OSError:
                candidate = discover(cfg["queue"])
                if (not candidate or "urn:uuid:" + candidate["uuid"] != identity
                        or candidate["uri"] == uri or telemetry.local_uri(candidate["uri"]).scheme != "ipps"):
                    raise
                uri = candidate["uri"]
                u = telemetry.local_uri(uri)
                a = telemetry.query_ipp(uri, pin)
            if a.get("printer-uuid") != [identity]:
                info["error"] = "La identidad IPP no coincide."
            else:
                rows = telemetry.ipp_readings(a, "IPPS" if u.scheme == "ipps" else "IPP")
                info = {k: a[k] for k in ("printer-state", "printer-state-reasons",
                                         "color-supported", "marker-low-levels",
                                         "printer-firmware-name") if k in a}
                info["connection"] = u.scheme.upper()
                if telemetry.blocked(a):
                    result = "BLOCKED"
                elif a.get("printer-state") in ([3], [4]) and a.get("color-supported") == [True]:
                    result = "AVAILABLE"
        except (*failures, subprocess.TimeoutExpired) as exc:
            info["error"] = str(exc)
            result = "UNKNOWN" if isinstance(exc, ValueError) or "certificate" in str(exc).lower() else "UNREACHABLE"
        # A CDM identity obtained over the pinned transport can also validate the endpoint.
        if pin and (result in {"AVAILABLE", "BLOCKED"} or full):
            try:
                host = telemetry.local_uri(uri).hostname
                ident = telemetry.cdm(host, pin, "system/v1/identity")
                if "urn:uuid:" + str(ident.get("deviceUuid")) != identity:
                    raise ValueError("Identidad EWS diferente.")
                info["sku"] = ident.get("skuIdentifier")
                info["firmware"] = ident.get("firmwareVersion")
                state = telemetry.cdm(host, pin, "system/v1/status").get("status")
                if not isinstance(state, str):
                    state = None
                info["ews_state"] = state
                if result == "AVAILABLE" and state in {"sleep", "sleeping", "asleep"}:
                    result = "SLEEP"
                if result == "UNKNOWN" and state in {"ready", "sleep", "sleeping"}:
                    # EWS alone is useful for telemetry, not authorization to print.
                    info["note"] = "EWS responde; IPP no confirmó disponibilidad de impresión."
                if full or len({r.color for r in rows if r.value is not None}) < 4:
                    ews = telemetry.cdm_readings(telemetry.cdm(host, pin, "supply/v1/suppliesPublic"))
                    if any(r.value == 0 or r.detail.lower() in {"empty", "depleted"} for r in ews):
                        result = "BLOCKED"
                    rows = merge(rows, ews)
                if full:
                    counters = telemetry.cdm(host, pin, "deviceUsage/v1/lifetimeCounters")
                    usage = counters.get("printUsage")
                    impressions = usage.get("impressions") if isinstance(usage, dict) else None
                    if isinstance(impressions, dict):
                        info["impressions"] = {key: value for key, value in impressions.items() if type(value) is int}
                if len({r.color for r in rows if r.value is not None}) < 4:
                    try:
                        rows = merge(rows, asyncio.run(snmp_bounded(host)))
                    except (OSError, TimeoutError, ImportError) as exc:
                        info["snmp_error"] = str(exc)
            except failures as exc:
                info["ews_error"] = str(exc)
        if result in {"AVAILABLE", "SLEEP"} and cfg["queue"] not in queues():
            info["error"] = "La cola seleccionada no está instalada."
            result = "UNKNOWN"
        if any(r.value == 0 for r in rows):
            result = "BLOCKED"
        self.engine.record(identity, result, rows, info)
        return result

    def find(self, name, queue):
        import win32print as w
        if not queue:
            raise RuntimeError("No hay cola para reconciliar.")
        with opened(queue) as handle:
            total = w.GetPrinter(handle, 2)["cJobs"]
            for start in range(0, max(total, 1), 100):
                for job in w.EnumJobs(handle, start, 100, 1):
                    if job["pDocument"] == name:
                        flag = job["Status"]
                        for mask, label in [(0x0104, "CANCELLED"), (0x0001, "PAUSED"),
                                            (0x0262, "BLOCKED"), (0x1080, "PRINTED"),
                                            (0x0010, "PRINTING")]:
                            if flag & mask:
                                return job["JobId"], label
                        return job["JobId"], "QUEUED"
        return None

    def capabilities(self, cfg):
        import win32con as c
        import win32print as w
        with opened(cfg["queue"]) as handle:
            p = w.GetPrinter(handle, 2)
            port = p["pPortName"]
            return dict(driver=p["pDriverName"], port=port, color=w.DeviceCapabilities(
                cfg["queue"], port, c.DC_COLORDEVICE), papers=w.DeviceCapabilities(cfg["queue"], port, c.DC_PAPERS))

    def send(self, cycle, cfg):
        import pywintypes
        try:
            job = print_page(cycle, cfg)
            # Bounded monitoring; a later invocation resumes reconciliation.
            for _ in range(4):
                visible = self.find(cycle["job"], cfg["queue"])
                if not visible or visible[1] not in {"QUEUED", "PRINTING"}:
                    break
                time.sleep(.5)
            return job
        except pywintypes.error as exc:
            raise RuntimeError(str(exc)) from exc


async def snmp_bounded(host):
    return await asyncio.wait_for(telemetry.query_snmp(host), timeout=3)


def merge(primary, fallback):
    rows = {r.color: r for r in primary}
    for r in fallback:
        if r.color not in rows or (rows[r.color].value is None and r.kind != "unknown"):
            rows[r.color] = r
    return list(rows.values())


def draw_pattern(dc, size, date, cycle_id, x, y, ydpi):
    import win32gui as g

    spec = g.LOGFONT()
    spec.lfFaceName = "Segoe UI"
    spec.lfHeight = -round(3 * ydpi / 25.4)
    font = g.CreateFontIndirect(spec)
    old = g.SelectObject(dc, font)
    try:
        g.SetBkMode(dc, 1)
        g.SetTextColor(dc, 0)
        text = pattern.caption(date, cycle_id)
        if not g.DrawText(dc, text, -1, (x(16), y(17), x(110), y(23)), 0x20 | 0x800)[0]:
            raise RuntimeError("No se pudo dibujar el identificador.")
    finally:
        g.SelectObject(dc, old)
        g.DeleteObject(font)
    count = 0
    for left, top, wmm, hmm, color in pattern.marks(size):
        r, green, b = bytes.fromhex(color[1:])
        brush = g.CreateSolidBrush(r | green << 8 | b << 16)
        try:
            if not g.FillRect(dc, (x(left), y(top), x(left + wmm), y(top + hmm)), brush):
                raise RuntimeError("No se pudo dibujar el patrón.")
            count += 1
        finally:
            g.DeleteObject(brush)
    return count


def print_page(cycle, cfg, *, preflight=False):
    """Create one color GDI page at physical scale; no dialogs or raw spool writes."""
    import ctypes
    import win32con as c
    import win32gui as g
    import win32print as w
    from ctypes import wintypes as t

    class DocInfo(ctypes.Structure):
        _fields_ = [("size", ctypes.c_int), ("name", t.LPCWSTR), ("output", t.LPCWSTR),
                    ("datatype", t.LPCWSTR), ("type", t.DWORD)]

    class DevModePrefix(ctypes.Structure):
        _fields_ = [("device", t.WCHAR * 32), ("spec", t.WORD), ("driver", t.WORD),
                    ("size", t.WORD), ("extra", t.WORD), ("fields", t.DWORD),
                    ("orientation", ctypes.c_short), ("paper", ctypes.c_short),
                    ("length", ctypes.c_short), ("width", ctypes.c_short),
                    ("scale", ctypes.c_short), ("copies", ctypes.c_short),
                    ("source", ctypes.c_short), ("quality", ctypes.c_short),
                    ("color", ctypes.c_short), ("duplex", ctypes.c_short)]

    api = ctypes.WinDLL("gdi32", use_last_error=True)
    create_dc = api.CreateDCW
    create_dc.argtypes = [t.LPCWSTR, t.LPCWSTR, t.LPCWSTR, ctypes.c_void_p]
    create_dc.restype = t.HDC
    spool = ctypes.WinDLL("winspool.drv", use_last_error=True)
    properties = spool.DocumentPropertiesW
    properties.argtypes = [t.HWND, t.HANDLE, t.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, t.DWORD]
    properties.restype = t.LONG
    for name in ("StartDocW", "StartPage", "EndPage", "EndDoc", "AbortDoc", "GetDeviceCaps"):
        fn = getattr(api, name)
        fn.argtypes = [t.HDC] + ({"StartDocW": [ctypes.POINTER(DocInfo)],
                                  "GetDeviceCaps": [ctypes.c_int]}.get(name, []))
        fn.restype = ctypes.c_int

    def require(ok, message):
        if ok <= 0:
            raise RuntimeError(message)

    queue = cfg["queue"]
    paper = c.DMPAPER_A4 if cfg["paper"] == "A4" else c.DMPAPER_LETTER
    with opened(queue) as handle:
        p = w.GetPrinter(handle, 2)
        if w.DeviceCapabilities(queue, p["pPortName"], c.DC_COLORDEVICE) != 1:
            raise RuntimeError("El controlador no informa soporte de color.")
        if paper not in w.DeviceCapabilities(queue, p["pPortName"], c.DC_PAPERS):
            raise RuntimeError("Formato de papel no admitido.")
        size = properties(None, int(handle), queue, None, None, 0)
        if not ctypes.sizeof(DevModePrefix) <= size <= 524288:
            raise RuntimeError("Tamaño de DEVMODE inesperado.")
        buffer = ctypes.create_string_buffer(size)
        require(properties(None, int(handle), queue, buffer, None, c.DM_OUT_BUFFER),
                "No se pudo leer el DEVMODE del controlador.")
        mode = DevModePrefix.from_buffer(buffer)
        mode.fields &= ~(c.DM_FORMNAME | c.DM_PAPERLENGTH | c.DM_PAPERWIDTH)
        mode.fields |= c.DM_COLOR | c.DM_PAPERSIZE | c.DM_COPIES | c.DM_ORIENTATION | c.DM_DUPLEX
        mode.color, mode.paper, mode.copies = c.DMCOLOR_COLOR, paper, 1
        mode.orientation, mode.duplex = c.DMORIENT_PORTRAIT, c.DMDUP_SIMPLEX
        require(properties(None, int(handle), queue, buffer, buffer, c.DM_IN_BUFFER | c.DM_OUT_BUFFER),
                "El controlador rechazó los ajustes.")
        if mode.color != c.DMCOLOR_COLOR or mode.paper != paper or mode.copies != 1:
            raise RuntimeError("El controlador modificó color, tamaño o copias.")
        dc = create_dc("WINSPOOL", queue, None, buffer)
        if not dc:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            xdpi, ydpi, ox, oy = [api.GetDeviceCaps(dc, n) for n in (88, 90, 112, 113)]
            x = lambda mm: round(mm * xdpi / 25.4) - ox
            y = lambda mm: round(mm * ydpi / 25.4) - oy
            width, height = [api.GetDeviceCaps(dc, n) for n in (8, 10)]
            if not (0 <= x(16) < x(110) <= width and 0 <= y(17) < y(34) <= height):
                raise RuntimeError("La región del patrón queda fuera del área imprimible.")
            if preflight:
                return dict(dpi=(xdpi, ydpi), pixels=(width, height), paper=cfg["paper"],
                            color=mode.color, copies=mode.copies)
            di = DocInfo(ctypes.sizeof(DocInfo), cycle["job"], None, None, 0)
            job = api.StartDocW(dc, ctypes.byref(di))
            require(job, "StartDoc no pudo abrir el trabajo.")
            try:
                require(api.StartPage(dc), "StartPage falló.")
                date = datetime.now(ZoneInfo("America/Bogota")).strftime("%d/%m/%Y")
                draw_pattern(dc, cfg["size"], date, cycle["id"], x, y, ydpi)
                require(api.EndPage(dc), "EndPage falló.")
                require(api.EndDoc(dc), "EndDoc falló.")
                return job
            except BaseException:
                api.AbortDoc(dc)
                raise
        finally:
            g.DeleteDC(dc)
