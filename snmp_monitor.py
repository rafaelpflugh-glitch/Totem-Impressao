import ipaddress
import random
import socket
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


# --- OIDs Padrão RFC 2790 (Host-Resources) e RFC 3805 (Printer-MIB) ---
OID_SYS_DESCR        = "1.3.6.1.2.1.1.1.0"
OID_SERIAL           = "1.3.6.1.2.1.43.5.1.1.17.1"
OID_PRT_RESET        = "1.3.6.1.2.1.43.5.1.1.3.1"  # 4 = powerCycleReset
OID_SYS_UPTIME       = "1.3.6.1.2.1.1.3.0"
OID_HR_DEV_STATUS    = "1.3.6.1.2.1.25.3.2.1.5.1"
OID_HR_PRN_STATUS    = "1.3.6.1.2.1.25.3.5.1.1.1"
OID_HR_ERR_STATE     = "1.3.6.1.2.1.25.3.5.1.2.1"
OID_LIFE_COUNT       = "1.3.6.1.2.1.43.10.2.1.4.1.1"

OID_INPUT_LVL_BASE   = "1.3.6.1.2.1.43.8.2.1.10.1"

OID_SUPPLY_DESC_BASE = "1.3.6.1.2.1.43.11.1.1.6.1"
OID_SUPPLY_MAX_BASE  = "1.3.6.1.2.1.43.11.1.1.8.1"
OID_SUPPLY_LVL_BASE  = "1.3.6.1.2.1.43.11.1.1.9.1"

OID_ALERT_SEV_BASE   = "1.3.6.1.2.1.43.18.1.1.2.1"
OID_ALERT_DESC_BASE  = "1.3.6.1.2.1.43.18.1.1.8.1"

PRINTER_STATUS_MAP = {
    1: "other",
    2: "unknown",
    3: "idle",
    4: "printing",
    5: "warmup",
}

# Erros no bitmask hrPrinterDetectedErrorState que bloqueiam novo Pix
BLOCKING_ERRORS = {
    "noPaper",
    "noToner",
    "doorOpen",
    "jammed",
    "offline",
    "serviceRequested",
    "inputTrayMissing",
    "inputTrayEmpty",
    "outputTrayMissing",
    "outputFull",
    "markerSupplyMissing",
}


# Rede fora do ar ou resposta SNMP malformada: tratados igualmente como "sem leitura"
SNMP_ERRORS = (OSError, ValueError, IndexError)


# --- Codificador / Decodificador ASN.1 BER minimalista para SNMPv2c ---
def _enc_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _enc_int(val: int) -> bytes:
    if val == 0:
        raw = b"\x00"
    else:
        raw = val.to_bytes((val.bit_length() + 8) // 8, "big", signed=True)
    return b"\x02" + _enc_len(len(raw)) + raw


def _enc_str(s: str) -> bytes:
    raw = s.encode("ascii")
    return b"\x04" + _enc_len(len(raw)) + raw


def _enc_oid(oid: str) -> bytes:
    parts = [int(x) for x in oid.strip(".").split(".")]
    out = bytearray([40 * parts[0] + parts[1]])
    for v in parts[2:]:
        if v == 0:
            out.append(0)
        else:
            chunks = []
            while v > 0:
                chunks.append(v & 0x7F)
                v >>= 7
            chunks.reverse()
            for idx, c in enumerate(chunks):
                out.append(c | (0x80 if idx < len(chunks) - 1 else 0))
    return b"\x06" + _enc_len(len(out)) + bytes(out)


def _enc_seq(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + _enc_len(len(body)) + body


def _dec_tlv(data: bytes, offset: int) -> Tuple[int, bytes, int]:
    tag = data[offset]
    offset += 1
    first = data[offset]
    offset += 1
    if first < 0x80:
        length = first
    else:
        nbytes = first & 0x7F
        length = int.from_bytes(data[offset : offset + nbytes], "big")
        offset += nbytes
    val = data[offset : offset + length]
    return tag, val, offset + length


def _dec_oid(raw: bytes) -> str:
    if not raw:
        return ""
    arcs = [raw[0] // 40, raw[0] % 40]
    val = 0
    for b in raw[1:]:
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            arcs.append(val)
            val = 0
    return ".".join(str(a) for a in arcs)


def _dec_val(tag: int, raw: bytes) -> Any:
    if tag == 0x02:  # INTEGER
        return int.from_bytes(raw, "big", signed=True)
    if tag in (0x41, 0x42, 0x43, 0x46):  # Counter32, Gauge32, TimeTicks, Counter64
        return int.from_bytes(raw, "big", signed=False)
    if tag == 0x04:  # OCTET STRING
        return raw
    if tag == 0x06:  # OID
        return _dec_oid(raw)
    if tag in (0x05, 0x80, 0x81, 0x82):  # NULL / NoSuchObject / EndOfMibView
        return None
    return raw


SNMP_READ_ATTEMPTS = 3
SNMP_BULK_SIZE = 10
_bulk_support: Dict[str, bool] = {}  # por IP; ausente = ainda não se sabe


class SimpleSNMP:
    def __init__(self, ip: str, community: str = "public", port: int = 161, timeout: float = 2.0):
        self.ip = ip
        self.community = community
        self.port = port
        self.timeout = timeout

    def build_packet(self, pdu_tag: int, oid: str, value: bytes = b"\x05\x00", bulk_size: int = 0) -> bytes:
        req_id = random.randint(1, 0x7FFFFFFF)
        varbind = _enc_seq(0x30, _enc_oid(oid) + value)
        varbind_list = _enc_seq(0x30, varbind)
        pdu = _enc_seq(pdu_tag, _enc_int(req_id) + _enc_int(0) + _enc_int(bulk_size) + varbind_list)
        return _enc_seq(0x30, _enc_int(1) + _enc_str(self.community) + pdu)

    def _request(self, pdu_tag: int, oid: str, value: bytes = b"\x05\x00") -> Tuple[Optional[str], Any, int]:
        return self.parse_response(self._exchange(pdu_tag, self.build_packet(pdu_tag, oid, value)))

    def _exchange(self, pdu_tag: int, packet: bytes) -> bytes:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            # UDP perde pacotes (Wi-Fi, VPN): repete a leitura no mesmo socket, que ainda aceita a
            # resposta atrasada. Escrita não se repete: reiniciaria a impressora duas vezes.
            attempts = 1 if pdu_tag == 0xA3 else SNMP_READ_ATTEMPTS
            sock.settimeout(self.timeout if attempts == 1 else self.timeout / 2)
            for attempt in range(1, attempts + 1):
                sock.sendto(packet, (self.ip, self.port))
                try:
                    return sock.recvfrom(8192)[0]
                except socket.timeout:
                    if attempt == attempts:
                        raise
        raise socket.timeout("sem resposta")

    @classmethod
    def parse_response(cls, resp: bytes) -> Tuple[Optional[str], Any, int]:
        varbinds = cls.parse_varbinds(resp)
        return varbinds[0] if varbinds else (None, None, 0x05)

    @staticmethod
    def parse_varbinds(resp: bytes) -> List[Tuple[str, Any, int]]:
        _, msg_body, _ = _dec_tlv(resp, 0)
        _, _, pos = _dec_tlv(msg_body, 0)         # version
        _, _, pos = _dec_tlv(msg_body, pos)       # community
        _, pdu_body, _ = _dec_tlv(msg_body, pos)  # GetResponse-PDU

        _, _, p = _dec_tlv(pdu_body, 0)           # req_id
        _, err_raw, p = _dec_tlv(pdu_body, p)     # error_status
        _, _, p = _dec_tlv(pdu_body, p)           # error_index
        if int.from_bytes(err_raw, "big", signed=True) != 0:
            return []

        _, vbl_body, _ = _dec_tlv(pdu_body, p)
        out: List[Tuple[str, Any, int]] = []
        pos = 0
        while pos < len(vbl_body):
            _, vb_body, pos = _dec_tlv(vbl_body, pos)
            _, oid_raw, vp = _dec_tlv(vb_body, 0)
            val_tag, val_raw, _ = _dec_tlv(vb_body, vp)
            out.append((_dec_oid(oid_raw), _dec_val(val_tag, val_raw), val_tag))
        return out

    def get(self, oid: str) -> Any:
        _, val, _ = self._request(0xA0, oid)
        return val

    def set_int(self, oid: str, value: int) -> bool:
        returned, _, _ = self._request(0xA3, oid, _enc_int(value))
        return returned is not None

    def walk(self, base_oid: str, max_items: int = 50) -> Dict[str, Any]:
        """Lê a tabela em blocos (GetBulk): pela VPN, cada pergunta custa uma ida e volta pela internet."""
        if _bulk_support.get(self.ip) is False:
            return self._walk_next(base_oid, max_items)
        try:
            results = self._walk_bulk(base_oid, max_items)
            _bulk_support[self.ip] = True
        except SNMP_ERRORS as exc:
            if isinstance(exc, socket.timeout) and _bulk_support.get(self.ip):
                raise  # já aceitou blocos antes: foi a rede que caiu
            results = self._walk_next(base_oid, max_items)
            _bulk_support[self.ip] = False
        return results

    def _walk_bulk(self, base_oid: str, max_items: int) -> Dict[str, Any]:
        results: Dict[str, Any] = {}
        current = base_oid
        prefix = base_oid + "."
        while len(results) < max_items:
            varbinds = self.parse_varbinds(
                self._exchange(0xA5, self.build_packet(0xA5, current, bulk_size=SNMP_BULK_SIZE))
            )
            if not varbinds or varbinds[0][2] in (0x80, 0x81):
                raise ValueError("GetBulk recusado")
            for oid, val, tag in varbinds:
                if tag == 0x82 or not oid.startswith(prefix) or oid[len(prefix):] in results:
                    return results
                results[oid[len(prefix):]] = val
                current = oid
        return results

    def _walk_next(self, base_oid: str, max_items: int) -> Dict[str, Any]:
        results: Dict[str, Any] = {}
        current = base_oid
        prefix = base_oid + "."
        for _ in range(max_items):
            next_oid, val, tag = self._request(0xA1, current)
            if not next_oid or tag == 0x82 or not next_oid.startswith(prefix) or next_oid == current:
                break
            suffix = next_oid[len(prefix):]
            results[suffix] = val
            current = next_oid
        return results


def restart_printer(ip: str, write_community: str) -> bool:
    """Reinicia a impressora pela Printer-MIB (exige community de escrita habilitada nela)."""
    try:
        return SimpleSNMP(ip, community=write_community).set_int(OID_PRT_RESET, 4)
    except SNMP_ERRORS:
        return False


def read_serial(ip: str, community: str = "public") -> str:
    try:
        return _as_text(SimpleSNMP(ip, community=community).get(OID_SERIAL))
    except SNMP_ERRORS:
        return ""


def find_printer_by_serial(
    serial: str, last_ip: str, community: str = "public", port: int = 161, wait_s: float = 3.0
) -> Optional[str]:
    """Procura a mesma impressora (nº de série) nos 254 endereços da rede em que ela estava."""
    try:
        net = ipaddress.ip_network(f"{last_ip}/24", strict=False)
    except ValueError:
        return None
    if not serial or not net.is_private:
        return None
    packet = SimpleSNMP("", community=community).build_packet(0xA0, OID_SERIAL)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for host in net.hosts():
            try:
                sock.sendto(packet, (str(host), port))
            except OSError:
                pass
        deadline = time.monotonic() + wait_s
        while (left := deadline - time.monotonic()) > 0:
            sock.settimeout(left)
            try:
                resp, (host, _) = sock.recvfrom(4096)
                if _as_text(SimpleSNMP.parse_response(resp)[1]) == serial:
                    return host
            except socket.timeout:
                break
            except SNMP_ERRORS:
                continue  # endereço sem SNMP (o Windows devolve erro de porta fechada)
    return None


def decode_error_bits(raw: Optional[bytes]) -> List[str]:
    """Decodifica hrPrinterDetectedErrorState conforme RFC 2790 (MSB = bit 0)."""
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        return []
    flags = []
    byte0_map = [
        (0x80, "lowPaper"),
        (0x40, "noPaper"),
        (0x20, "lowToner"),
        (0x10, "noToner"),
        (0x08, "doorOpen"),
        (0x04, "jammed"),
        (0x02, "offline"),
        (0x01, "serviceRequested"),
    ]
    b0 = raw[0]
    for mask, name in byte0_map:
        if b0 & mask:
            flags.append(name)

    if len(raw) >= 2:
        byte1_map = [
            (0x80, "inputTrayMissing"),
            (0x40, "outputTrayMissing"),
            (0x20, "markerSupplyMissing"),
            (0x10, "outputNearFull"),
            (0x08, "outputFull"),
            (0x04, "inputTrayEmpty"),
            (0x02, "overduePreventMaint"),
        ]
        b1 = raw[1]
        for mask, name in byte1_map:
            if b1 & mask:
                flags.append(name)
    return flags


@dataclass
class PrinterSnapshot:
    online: bool
    model: str = ""
    status: str = "offline"
    life_count: Optional[int] = None
    error_flags: List[str] = field(default_factory=list)
    critical_alerts: List[str] = field(default_factory=list)
    supplies: Dict[str, Optional[int]] = field(default_factory=dict)
    is_color: bool = False
    can_accept_job: bool = False
    block_reason: str = ""
    uptime_seconds: Optional[float] = None
    paper_sheets: Optional[int] = None  # None = a impressora não informa quantidade exata


def _detect_color_from_supplies(supplies: Dict[str, Optional[int]]) -> bool:
    """Detecta impressora colorida pela presença de suprimentos Ciano/Magenta/Amarelo."""
    joined = " ".join(supplies.keys()).lower()
    hits = 0
    for group in (
        ("cyan", "ciano"),
        ("magenta",),
        ("yellow", "amarelo", "amarel"),
    ):
        if any(tok in joined for tok in group):
            hits += 1
    return hits >= 2


def _as_text(val: Any) -> str:
    if isinstance(val, (bytes, bytearray)):
        raw = bytes(val).strip(b"\x00 ")
        if not raw:
            return ""
        try:
            text = raw.decode("utf-8")
            # Corrige eventual mojibake UTF-8 gravado/lido duas vezes
            if "Ã" in text and any(seq in text for seq in ("Ã§", "Ã£", "Ã©", "Ã¡", "Ã³", "Ãº", "Ã­", "Ãµ")):
                try:
                    return text.encode("latin-1").decode("utf-8").strip()
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            return text.strip()
        except UnicodeDecodeError:
            # Lexmark e algumas impressoras enviam strings PT-BR em CP850/OEM (ex.: 0x87=ç, 0xc6=ã)
            if any(0x80 <= b <= 0x9F or b in (0xA0, 0xA1, 0xA2, 0xA3, 0xC6, 0xE4) for b in raw):
                try:
                    return raw.decode("cp850").strip()
                except UnicodeDecodeError:
                    pass
            return raw.decode("latin-1", errors="ignore").strip()
    return str(val or "").strip()


def read_printer_snapshot(ip: str, community: str = "public") -> PrinterSnapshot:
    snmp = SimpleSNMP(ip, community=community)
    try:
        sys_descr = _as_text(snmp.get(OID_SYS_DESCR))
        status_code = snmp.get(OID_HR_PRN_STATUS)
        life_count = snmp.get(OID_LIFE_COUNT)
        err_raw = snmp.get(OID_HR_ERR_STATE)
        uptime = snmp.get(OID_SYS_UPTIME)
    except SNMP_ERRORS as exc:
        return PrinterSnapshot(online=False, block_reason=f"Sem resposta SNMP: {exc}")

    status_str = PRINTER_STATUS_MAP.get(status_code, f"code_{status_code}")
    error_flags = decode_error_bits(err_raw)

    # Verifica se todas as bandejas com leitura conhecida estão sem papel (0)
    all_trays_empty = False
    paper_sheets: Optional[int] = None
    try:
        tray_levels = snmp.walk(OID_INPUT_LVL_BASE)
        known_levels = [v for v in tray_levels.values() if isinstance(v, int) and v != -2]
        if known_levels and all(v == 0 for v in known_levels):
            all_trays_empty = True
        # Nível negativo é "desconhecido" ou "tem algum": aí não dá para somar
        if known_levels and all(isinstance(v, int) and v >= 0 for v in tray_levels.values()):
            paper_sheets = sum(tray_levels.values())
    except SNMP_ERRORS:
        pass

    # Lê alertas críticos (severidade 3 = critical na Printer-MIB)
    critical_alerts: List[str] = []
    try:
        sevs = snmp.walk(OID_ALERT_SEV_BASE)
        descs = snmp.walk(OID_ALERT_DESC_BASE)
        for idx, sev in sevs.items():
            if sev == 3:
                desc = _as_text(descs.get(idx, "Alerta crítico"))
                if desc:
                    critical_alerts.append(desc)
    except SNMP_ERRORS:
        pass

    # Lê percentual dos suprimentos (toner, unidade de imagem, kit manutenção)
    supplies: Dict[str, Optional[int]] = {}
    try:
        s_descs = snmp.walk(OID_SUPPLY_DESC_BASE)
        s_max = snmp.walk(OID_SUPPLY_MAX_BASE)
        s_lvl = snmp.walk(OID_SUPPLY_LVL_BASE)
        for idx, name_raw in s_descs.items():
            name = _as_text(name_raw)
            mx = s_max.get(idx)
            lv = s_lvl.get(idx)
            if isinstance(mx, int) and isinstance(lv, int) and mx > 0 and lv >= 0:
                supplies[name] = round((lv / mx) * 100)
            else:
                supplies[name] = None
    except SNMP_ERRORS:
        pass

    # Regra de Preflight: só libera Pix se máquina estiver pronta, com papel e sem falhas
    blocking = [f for f in error_flags if f in BLOCKING_ERRORS]
    if life_count is None:
        can_accept, reason = False, "Contador SNMP indisponível"
    elif blocking:
        can_accept, reason = False, f"Erro físico detectado: {', '.join(blocking)}"
    elif all_trays_empty:
        can_accept, reason = False, "Todas as bandejas sem papel"
    elif critical_alerts:
        can_accept, reason = False, f"Alerta crítico: {'; '.join(critical_alerts)}"
    elif status_str not in ("idle", "warmup"):
        can_accept, reason = False, f"Impressora ocupada/indisponível ({status_str})"
    else:
        can_accept, reason = True, "Pronta"

    return PrinterSnapshot(
        online=True,
        model=sys_descr,
        status=status_str,
        life_count=life_count,
        error_flags=error_flags,
        critical_alerts=critical_alerts,
        supplies=supplies,
        is_color=_detect_color_from_supplies(supplies),
        can_accept_job=can_accept,
        block_reason=reason,
        uptime_seconds=uptime / 100.0 if isinstance(uptime, int) else None,
        paper_sheets=paper_sheets,
    )