import importlib
import struct

import pytest


def test_ipp_multivalues_and_unknown_levels():
    p = importlib.import_module("ink14app.telemetry")
    def field(tag, key, value):
        return bytes([tag]) + struct.pack(">H", len(key)) + key + struct.pack(">H", len(value)) + value
    data = b"\x02\x00\x00\x00\x00\x00\x00\x01\x04"
    data += field(0x44, b"marker-colors", b"#000000") + field(0x44, b"", b"#00FFFF")
    data += field(0x21, b"marker-levels", struct.pack(">i", 0))
    data += field(0x21, b"", struct.pack(">i", -2)) + b"\x03"
    a = p.parse_ipp(data)
    rows = p.ipp_readings(a)
    assert [(r.color, r.value, r.kind) for r in rows] == [
        ("K", 0, "estimated"), ("C", None, "unknown")]
    assert p.blocked(a)
    with pytest.raises(ValueError):
        p.parse_ipp(data[:-1])


def test_incomplete_ipp_does_not_assign_colors_by_position():
    p = importlib.import_module("ink14app.telemetry")
    assert p.ipp_readings({"marker-levels": [80, 20]}) == []
    assert not p.blocked({"printer-state-reasons": ["marker-supply-low-warning"]})


def test_ews_and_snmp_keep_unknown_units():
    p = importlib.import_module("ink14app.telemetry")
    xml = b"<Root><Consumable><Color>Cyan</Color><RemainingPercentage>21</RemainingPercentage></Consumable><Consumable><Color>Black</Color><Status>low</Status></Consumable></Root>"
    assert [(r.color, r.value, r.kind) for r in p.ews_readings(xml)] == [
        ("C", 21, "estimated"), ("K", None, "qualitative")]
    rs = p.snmp_readings({(1, 2): {3: 5, 4: 3, 5: 5, 6: "Magenta", 7: 3, 8: 100, 9: -3}},
                         {(1, 5): "magenta"})
    assert [(r.color, r.value, r.kind) for r in rs] == [("M", None, "qualitative")]


def test_pattern_is_one_page_with_ink_only_in_small_region():
    p = importlib.import_module("ink14app.pattern")
    svg = p.svg("A4", "small", "27/11/2026", "abcdef12")
    assert 'width="210mm"' in svg and 'height="297mm"' in svg
    assert "abcdef12" in svg
    assert all(c in svg for c in ("#000000", "#00ffff", "#ff00ff", "#ffff00"))
    assert max(x + w for x, y, w, h, c in p.marks("small")) < 90


def test_discovery_rejects_unrelated_or_ambiguous_queue():
    w = importlib.import_module("ink14app.windows")
    q = "HP Smart Tank 580-590 series [HPABC123]"
    hp = {"name": "HP Smart Tank 580-590 series [ABC123]", "uuid": "test",
          "uri": "ipps://192.0.2.10:631/ipp/print"}
    assert w.match_pnp(q, [hp]) == hp
    assert w.match_pnp(q, [hp, hp | {"uuid": "other"}]) is None
    assert w.match_pnp("Microsoft Print to PDF", [hp]) is None


@pytest.mark.parametrize("uris, expected", [
    (["http://10.0.0.50:631/ipp/print", "http://10.0.0.50/#hId-pgAirPrint",
      "https://10.0.0.50:631/ipp/print"], "ipps://10.0.0.50:631/ipp/print"),
    (["https://10.0.0.51:631/ipp/print", "ipps://10.0.0.50:631/ipp/print"],
     "ipps://10.0.0.50:631/ipp/print"),
    (["http://10.0.0.50:631/ipp/print", "https://10.0.0.50/#hId-pgAirPrint"], None),
])
def test_discovery_reads_the_secure_print_address_windows_registered(monkeypatch, uris, expected):
    import json
    from types import SimpleNamespace
    w = importlib.import_module("ink14app.windows")
    device = {"name": "HP Smart Tank 580-590 series [ABC123]", "uuid": "test", "uris": uris}
    monkeypatch.setattr(w.subprocess, "run",
                        lambda *_, **__: SimpleNamespace(returncode=0, stdout=json.dumps([device])))
    found = w.discover("HP Smart Tank 580-590 series [ABC123]")
    assert (found and found["uri"]) == expected


def test_cdm_prefers_tanks_to_cartridges():
    p = importlib.import_module("ink14app.telemetry")
    rows = p.cdm_readings({"suppliesList": [
        dict(supplyType="inkCartridge", supplyColorCode="K", percentLifeDisplay=0),
        dict(supplyType="inkTank", supplyColorCode="K", percentLifeDisplay=70),
        dict(supplyType="inkTank", supplyColorCode="M", supplyState="low"),
    ]})
    assert [(r.color, r.value, r.kind) for r in rows] == [
        ("K", 70, "estimated"), ("M", None, "qualitative")]


def test_cdm_ignores_unexpected_supplies():
    p = importlib.import_module("ink14app.telemetry")
    assert p.cdm_readings({"suppliesList": None}) == []
    assert p.cdm_readings({"suppliesList": [None, "unknown",
        {"supplyType": [], "supplyColorCode": {}},
        {"supplyType": "inkTank", "supplyColorCode": []}]}) == []


def test_probe_ignores_malformed_optional_cdm_fields(monkeypatch):
    from types import SimpleNamespace
    from ink14app import windows as w

    settings = dict(uri="ipps://10.0.0.1/ipp/print", queue="synthetic", identity="urn:uuid:fixture", pin="a"*64)
    engine = SimpleNamespace(settings=lambda: settings, record=lambda *args: None)
    monkeypatch.setattr(w, "queues", lambda: ["synthetic"])
    monkeypatch.setattr(w, "snmp_bounded", fake_snmp)
    monkeypatch.setattr(w.telemetry, "query_ipp", lambda *_: {
        "printer-uuid": ["urn:uuid:fixture"], "printer-state": [3], "color-supported": [True],
    })
    replies = iter([{"deviceUuid": "fixture"}, {"status": []}, {}, {"printUsage": None}])
    monkeypatch.setattr(w.telemetry, "cdm", lambda *_: next(replies))
    assert w.Printer(engine).probe(full=True) == "AVAILABLE"


async def fake_snmp(_host):
    return []


def test_certificate_failure_cannot_authorize_print(monkeypatch):
    import ssl
    from types import SimpleNamespace
    from ink14app import windows as w

    settings = dict(uri="ipps://10.0.0.1/ipp/print", queue="synthetic", identity="urn:uuid:fixture", pin="a"*64)
    engine = SimpleNamespace(settings=lambda: settings, record=lambda *args: None)

    def rejected(*_):
        raise ssl.SSLError("Certificate rejected")

    monkeypatch.setattr(w.telemetry, "query_ipp", rejected)
    monkeypatch.setattr(w, "discover", lambda _: None)
    monkeypatch.setattr(w.telemetry, "cdm", rejected)
    assert w.Printer(engine).probe(full=True) == "UNKNOWN"


def test_pattern_draws_to_memory_without_opening_spooler():
    import ctypes
    from ctypes import wintypes
    import win32gui
    from ink14app.windows import draw_pattern

    api = ctypes.WinDLL("gdi32")
    api.CreateCompatibleDC.argtypes = [wintypes.HDC]
    api.CreateCompatibleDC.restype = wintypes.HDC
    dc = api.CreateCompatibleDC(None)
    assert dc
    try:
        assert draw_pattern(dc, "small", "27/11/2026", "abcdef1234",
                            lambda x: round(x * 10), lambda y: round(y * 10), 254) == 28
    finally:
        win32gui.DeleteDC(dc)
