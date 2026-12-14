from datetime import datetime
import importlib
from zoneinfo import ZoneInfo

import pytest

TZ = ZoneInfo("America/Bogota")
NOW = int(datetime(2026, 1, 10, 12, 0, tzinfo=TZ).timestamp())
DAY = 86400


def cycle(state, **fields):
    return dict(id="abcdef1234567890", state=state, due=NOW - DAY, snoozed=None, evidence=None) | fields


@pytest.mark.parametrize("c, availability, title, action, emphasis", [
    (cycle("SCHEDULED", due=NOW + 14 * DAY), "AVAILABLE", "Todo al día", "print", False),
    (cycle("DUE"), "AVAILABLE", "Toca imprimir el patrón", "print", True),
    (cycle("WAITING_FOR_USER", evidence="Impresora accesible; falta autorización."), "AVAILABLE",
     "Toca imprimir el patrón", "print", True),
    (cycle("WAITING_FOR_PRINTER"), "UNREACHABLE", "No encuentro la impresora", "check", True),
    (cycle("WAITING_FOR_PRINTER"), "AVAILABLE", "Toca imprimir el patrón", "print", True),
    (cycle("WAITING_FOR_USER", evidence="BLOCKED"), "BLOCKED",
     "La impresora necesita atención", "check", True),
    (cycle("SNOOZED", snoozed=NOW + DAY), "AVAILABLE", "Pospuesto", "print", False),
    (cycle("WAITING_FOR_PRINTER", snoozed=NOW + DAY), "UNREACHABLE", "Pospuesto", "print", False),
    (cycle("SUBMITTING"), "AVAILABLE", "Imprimiendo…", None, False),
    (cycle("PRINTING", evidence="Cola: PRINTING"), "AVAILABLE", "Imprimiendo…", None, False),
    (cycle("PRINTING", evidence="Cola: BLOCKED"), "AVAILABLE", "La hoja está en cola", None, False),
    (cycle("UNVERIFIED"), "AVAILABLE", "¿Salió la hoja?", "confirm", True),
    (cycle("FAILED", evidence="No se pudo inspeccionar la cola"), "AVAILABLE",
     "No se pudo imprimir", "print", True),
])
def test_home_states_one_thing_and_offers_one_action(c, availability, title, action, emphasis):
    home = importlib.import_module("ink14app.home")
    view = home.describe(c, "synthetic", availability, NOW)
    assert (view.title, view.action, view.emphasis) == (title, action, emphasis)
    assert view.icon in importlib.import_module("ink14app.icons").PATHS
    assert bool(view.button) == bool(action)


def test_home_asks_for_a_printer_before_anything_else():
    home = importlib.import_module("ink14app.home")
    view = home.describe(cycle("DUE"), "", None, NOW)
    assert (view.title, view.action) == ("Elige tu impresora", "settings")
    assert not view.snooze


@pytest.mark.parametrize("state, title", [("PRINTING", "Imprimiendo…"), ("UNVERIFIED", "¿Salió la hoja?")])
def test_a_pending_page_stays_visible_without_a_selected_printer(state, title):
    home = importlib.import_module("ink14app.home")
    assert home.describe(cycle(state), "", None, NOW).title == title


def test_home_details_are_readable():
    home = importlib.import_module("ink14app.home")
    scheduled = home.describe(cycle("SCHEDULED", due=NOW + 14 * DAY), "synthetic", "AVAILABLE", NOW)
    assert scheduled.detail == "Próximo patrón en 14 días · 24 ene"
    tomorrow = home.describe(cycle("SCHEDULED", due=NOW + DAY), "synthetic", "AVAILABLE", NOW)
    assert tomorrow.detail == "Próximo patrón en 1 día · 11 ene"
    check = home.describe(cycle("UNVERIFIED"), "synthetic", "AVAILABLE", NOW)
    assert "abcdef12" in check.detail
    assert home.footer("AVAILABLE", NOW - 600, NOW) == "Impresora lista · comprobada 11:50"
    assert home.footer("UNREACHABLE", NOW - DAY, NOW) == "Impresora sin respuesta · comprobada 9 ene · 12:00"
    assert home.footer(None, None, NOW) == "Impresora sin comprobar"


def test_snooze_is_offered_only_while_maintenance_is_pending():
    home = importlib.import_module("ink14app.home")
    offered = {state: home.describe(cycle(state), "synthetic", "AVAILABLE", NOW).snooze
               for state in ("DUE", "SCHEDULED", "PRINTING", "UNVERIFIED")}
    assert offered == {"DUE": True, "SCHEDULED": False, "PRINTING": False, "UNVERIFIED": False}
