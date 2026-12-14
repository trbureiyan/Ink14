"""What the Inicio screen says for each cycle state. No Qt imports."""
from collections import namedtuple
from datetime import datetime
from math import ceil
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Bogota")
MONTHS = "ene feb mar abr may jun jul ago sep oct nov dic".split()
PRINTER = dict(AVAILABLE="Impresora lista", SLEEP="Impresora en reposo",
               BLOCKED="La impresora requiere atención", UNREACHABLE="Impresora sin respuesta",
               OFF="Impresora apagada", UNKNOWN="Estado de la impresora desconocido")

View = namedtuple("View", "icon tone title detail button action emphasis snooze retry",
                  defaults=("", None, False, False, False))


def local(stamp):
    return datetime.fromtimestamp(stamp, TZ)


def day(stamp):
    d = local(stamp)
    return f"{d.day} {MONTHS[d.month - 1]}"


def describe(c, queue, availability, now):
    """One headline, one detail and at most one main action."""
    state, evidence = c["state"], c["evidence"] or ""
    if state in {"SUBMITTING", "PRINTING"}:
        if evidence in {"Cola: BLOCKED", "Cola: PAUSED"}:
            return View("alert-triangle", "warning", "La hoja está en cola",
                        "Revisa la impresora y la cola de Windows: algo la detiene.")
        return View("printer", "accent", "Imprimiendo…", "Esperando a que Windows termine de enviar la hoja.")
    if state == "UNVERIFIED":
        return View("help-circle", "warning", "¿Salió la hoja?", f"Revisa que tenga el código {c['id'][:8]}.",
                    "Sí, salió", "confirm", True, retry=True)
    if not queue:
        return View("settings", "muted", "Elige tu impresora", "Selecciónala en Ajustes para empezar.",
                    "Abrir Ajustes", "settings", True)
    if c["snoozed"] and c["snoozed"] > now:
        return View("clock", "muted", "Pospuesto",
                    f"Te lo recuerdo el {day(c['snoozed'])} a las {local(c['snoozed']):%H:%M}.",
                    "Imprimir ahora", "print", snooze=True)
    if state == "SCHEDULED":
        days = max(0, ceil((c["due"] - now) / 86400))
        return View("circle-check", "success", "Todo al día",
                    f"Próximo patrón en {days} {'día' if days == 1 else 'días'} · {day(c['due'])}",
                    "Imprimir antes", "print")
    if availability == "BLOCKED":
        return View("alert-triangle", "warning", "La impresora necesita atención",
                    "Revisa el papel, la tinta y las tapas.", "Comprobar de nuevo", "check", True, True)
    if state.startswith("WAITING") and availability not in {"AVAILABLE", "SLEEP"}:
        return View("plug-connected-x", "warning", "No encuentro la impresora",
                    "Enciéndela y comprueba que esté en la red.", "Comprobar de nuevo", "check", True, True)
    if state == "FAILED":
        return View("alert-triangle", "danger", "No se pudo imprimir", evidence,
                    "Imprimir ahora", "print", True, True)
    detail = ("La hoja anterior no salió. Puedes imprimirla de nuevo."
              if evidence == "El usuario verificó que no salió la página" else f"Vencido desde el {day(c['due'])}.")
    return View("printer", "accent", "Toca imprimir el patrón", detail, "Imprimir ahora", "print", True, True)


def footer(availability, checked, now):
    if not checked:
        return "Impresora sin comprobar"
    stamp = f"{local(checked):%H:%M}"
    if local(checked).date() != local(now).date():
        stamp = f"{day(checked)} · {stamp}"
    return f"{PRINTER.get(availability, PRINTER['UNKNOWN'])} · comprobada {stamp}"
