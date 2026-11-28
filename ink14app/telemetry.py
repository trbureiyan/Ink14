"""Read-only bounded IPP and consumable normalization. Never substitutes estimates."""
from dataclasses import dataclass
import http.client
import hashlib
import hmac
import ipaddress
import json
import re
import ssl
import struct
from urllib.parse import urlsplit
from xml.etree import ElementTree

ATTRS = """printer-uuid printer-dns-sd-name printer-make-and-model printer-name
printer-state printer-state-reasons printer-is-accepting-jobs color-supported
marker-levels marker-names marker-colors marker-high-levels marker-low-levels
printer-impressions-completed printer-device-id printer-firmware-name
printer-firmware-version""".split()
LIMIT = 262144
COLOR_KEYS = {
    "black": "K", "negro": "K", "#000000": "K", "cyan": "C", "cian": "C",
    "#00ffff": "C", "magenta": "M", "#ff00ff": "M", "yellow": "Y",
    "amarillo": "Y", "#ffff00": "Y",
}


@dataclass(frozen=True)
class Reading:
    color: str
    value: int | float | None
    unit: str | None
    source: str
    kind: str
    detail: str = ""


def local_uri(uri):
    u = urlsplit(uri)
    if u.scheme not in {"ipp", "ipps"} or u.username or u.password or u.query or u.fragment:
        raise ValueError("Se requiere una URI IPP/IPPS local sin credenciales.")
    if not u.hostname or not u.path.startswith("/") or u.port not in {None, 631, 443}:
        raise ValueError("Dirección IPP no válida.")
    ip = ipaddress.ip_address(u.hostname)
    if ip.version != 4 or not any(ip in ipaddress.ip_network(net)
                                   for net in ("10.0.0.0/8", "172.16.0.0/12",
                                               "192.168.0.0/16", "169.254.0.0/16")):
        raise ValueError("Solo se admiten direcciones IPv4 privadas o link-local.")
    return u


def ipp_request(uri):
    def field(tag, name, value):
        a, b = name.encode(), value.encode()
        return bytes([tag]) + struct.pack(">H", len(a)) + a + struct.pack(">H", len(b)) + b
    return (b"\x02\x00\x00\x0b\x00\x00\x00\x01\x01"
            + field(0x47, "attributes-charset", "utf-8")
            + field(0x48, "attributes-natural-language", "en")
            + field(0x45, "printer-uri", uri)
            + b"".join(field(0x44, "requested-attributes" if i == 0 else "", name)
                       for i, name in enumerate(ATTRS)) + b"\x03")


def parse_ipp(data):
    if not 9 <= len(data) <= LIMIT or data[0] not in (1, 2):
        raise ValueError("Cabecera IPP incorrecta.")
    status, request = struct.unpack_from(">HI", data, 2)
    if status > 0x00ff or request != 1:
        raise ValueError(f"Respuesta IPP no utilizable: {status:#x}.")
    i, name, group, attrs = 8, "", 0, {}

    def take(n):
        nonlocal i
        if i + n > len(data):
            raise ValueError("Respuesta IPP truncada.")
        result = data[i:i+n]
        i += n
        return result

    while i < len(data):
        tag = take(1)[0]
        if tag == 3:
            return attrs
        if tag < 0x10:
            group, name = tag, ""
            continue
        key = take(int.from_bytes(take(2), "big"))
        if key:
            name = key.decode("ascii", "replace")
        value = take(int.from_bytes(take(2), "big"))
        if group != 4 or not name:
            continue
        if tag in (0x21, 0x23) and len(value) == 4:
            decoded = int.from_bytes(value, "big", signed=True)
        elif tag == 0x22 and len(value) == 1:
            decoded = bool(value[0])
        elif tag in (0x41, 0x42, 0x44, 0x45, 0x47, 0x48):
            decoded = value.decode("utf-8", "replace")
        else:
            decoded = None
        attrs.setdefault(name, []).append(decoded)
    raise ValueError("Falta fin de atributos IPP.")


def https(host, port, pin):
    if not pin:
        return http.client.HTTPSConnection(host, port, timeout=2)
    # This unit has a self-signed certificate. Check the enrolled certificate
    # before transmitting any HTTP request, including on a new connection.
    class Pinned(http.client.HTTPSConnection):
        def connect(self):
            super().connect()
            actual = hashlib.sha256(self.sock.getpeercert(binary_form=True)).hexdigest()
            if not hmac.compare_digest(actual, pin):
                self.close()
                raise ssl.SSLError("Cambió el certificado de la impresora.")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return Pinned(host, port, timeout=2, context=context)


def query_ipp(uri, pin=""):
    u = local_uri(uri)
    conn = (https(u.hostname, u.port or 631, pin) if u.scheme == "ipps" else
            http.client.HTTPConnection(u.hostname, u.port or 631, timeout=2))
    try:
        conn.request("POST", u.path, ipp_request(uri), {"Content-Type": "application/ipp"})
        reply = conn.getresponse()
        if reply.status != 200 or (reply.getheader("Content-Type") and
                                   reply.headers.get_content_type() != "application/ipp"):
            raise ValueError(f"HTTP {reply.status}; no es una respuesta IPP válida.")
        return parse_ipp(reply.read(LIMIT + 1))
    finally:
        conn.close()


def color_of(text):
    # Do not guess channels from positional order, mixed colors or supply index.
    text = str(text).strip().lower()
    if text in COLOR_KEYS:
        return COLOR_KEYS[text]
    colors = {COLOR_KEYS[w] for w in re.findall(r"[a-z]+", text) if w in COLOR_KEYS}
    return next(iter(colors)) if len(colors) == 1 else None


def ipp_readings(a, source="IPP"):
    rows = []
    values = a.get("marker-levels", [])
    colors, names = a.get("marker-colors", []), a.get("marker-names", [])
    for i, value in enumerate(values):
        color = (color_of(colors[i]) if len(colors) == len(values) else None) or (
            color_of(names[i]) if len(names) == len(values) else None)
        if color:
            known = type(value) is int and 0 <= value <= 100
            detail = "Hay tinta; nivel no informado" if value == -3 else ""
            yield_row = Reading(color, value if known else None, "%" if known else None,
                                source, "estimated" if known else ("qualitative" if detail else "unknown"),
                                detail)
            # Return a list so an empty unsupported response is unambiguous.
            rows.append(yield_row)
    return rows


def blocked(attrs):
    reasons = {re.sub(r"-(error|warning|report)$", "", str(v))
               for v in attrs.get("printer-state-reasons", [])}
    return (attrs.get("printer-is-accepting-jobs") == [False]
            or 5 in attrs.get("printer-state", [])
            or bool(reasons & {"media-empty", "media-jam", "door-open", "cover-open",
                               "marker-supply-empty", "toner-empty", "paused", "offline"})
            or any(r.value == 0 for r in ipp_readings(attrs)))


def snmp_readings(supplies, colorants):
    rows = []
    for (device, _), row in supplies.items():
        # consumed supplies of type ink/ink cartridge only, not waste tanks.
        if row.get(4) != 3 or row.get(5) not in {5, 6}:
            continue
        label = colorants.get((device, row.get(3)), row.get(6))
        color = color_of(label)
        if not color:
            continue
        level, maximum, unit = row.get(9), row.get(8), row.get(7)
        if type(level) is int and level >= 0:
            if unit == 19 and level <= 100:
                rows.append(Reading(color, level, "%", "SNMP", "estimated"))
            elif unit not in (None, 1, 2) and type(maximum) is int and 0 <= level <= maximum and maximum:
                rows.append(Reading(color, round(100 * level / maximum, 1), "%", "SNMP", "estimated"))
            else:
                rows.append(Reading(color, None, None, "SNMP", "unknown"))
        else:
            detail = "Hay tinta; nivel no informado" if level == -3 else ""
            rows.append(Reading(color, None, None, "SNMP", "qualitative" if detail else "unknown", detail))
    return rows


def ews_readings(data):
    if len(data) > LIMIT or b"<!" in data or b"\x00" in data:
        raise ValueError("XML no admitido.")
    root = ElementTree.fromstring(data)
    rows = []
    for element in root.iter():
        tags = {child.tag.rsplit("}", 1)[-1].lower(): (child.text or "").strip()
                for child in element}
        color = color_of(tags.get("color") or tags.get("consumablecolor"))
        if not color:
            continue
        raw = tags.get("remainingpercentage", tags.get("filllevelpercent", ""))
        detail = tags.get("status", tags.get("consumablestatus", ""))
        value = int(raw) if re.fullmatch(r"[0-9]{1,3}", raw) and int(raw) <= 100 else None
        rows.append(Reading(color, value, "%" if value is not None else None, "EWS",
                            "estimated" if value is not None else ("qualitative" if detail else "unknown"),
                            detail[:80]))
    return rows


def query_ews(host):
    conn = http.client.HTTPConnection(host, 80, timeout=1.5)
    try:
        conn.request("GET", "/DevMgmt/ConsumableConfigDyn.xml")
        response = conn.getresponse()
        if response.status != 200:
            return []
        return ews_readings(response.read(LIMIT + 1))
    finally:
        conn.close()


def cdm(host, pin, path):
    conn = https(host, 443, pin)
    try:
        conn.request("GET", "/cdm/" + path, headers={"Accept": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"EWS HTTP {response.status}")
        data = response.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError("Respuesta EWS demasiado larga.")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError("Respuesta EWS inesperada.")
        return result
    finally:
        conn.close()


def cdm_readings(data):
    rows = []
    supplies = data.get("suppliesList")
    if not isinstance(supplies, list):
        return rows
    for row in supplies:
        if not isinstance(row, dict) or row.get("supplyType") != "inkTank":
            continue
        color = row.get("supplyColorCode")
        if color not in ("C", "M", "Y", "K"):
            continue
        value, detail = row.get("percentLifeDisplay"), str(row.get("supplyState", ""))[:80]
        known = type(value) is int and 0 <= value <= 100
        rows.append(Reading(color, value if known else None,
                            "%" if known else None, "EWS/CDM", "estimated" if known else
                            ("qualitative" if detail else "unknown"), detail))
    return rows


async def query_snmp(host):
    from pysnmp.hlapi.v3arch.asyncio import (
        CommunityData, ContextData, ObjectIdentity, ObjectType, SnmpEngine,
        UdpTransportTarget, walk_cmd,
    )
    target = await UdpTransportTarget.create((host, 161), timeout=.7, retries=0)
    engine = SnmpEngine()

    async def walk(prefix):
        rows = {}
        async for error, status, _, bindings in walk_cmd(
            engine, CommunityData("public", mpModel=1), target, ContextData(),
            ObjectType(ObjectIdentity(prefix)), lexicographicMode=False, maxRows=60,
        ):
            if error or status:
                raise OSError(f"SNMP: {error or status}")
            for oid, value in bindings:
                key = tuple(oid.get_oid())[-3:]
                try:
                    value = int(value)
                except (ValueError, TypeError):
                    value = value.prettyPrint()
                rows.setdefault(key[1:], {})[key[0]] = value
        return rows
    try:
        supply = await walk("1.3.6.1.2.1.43.11.1.1")
        colors = await walk("1.3.6.1.2.1.43.12.1.1")
        return snmp_readings(supply, {k: v.get(4) for k, v in colors.items()})
    finally:
        engine.close_dispatcher()
