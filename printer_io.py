import http.client
import socket
import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from snmp_monitor import BLOCKING_ERRORS, read_printer_snapshot


@dataclass
class PrintAuditResult:
    status: str  # SUCCESS | PREFLIGHT_BLOCKED | SEND_ERROR | PRINTER_FAULT | TIMEOUT
    message: str
    count_before: Optional[int] = None
    count_after: Optional[int] = None
    expected_delta: int = 0
    actual_delta: int = 0


# --- Cliente IPP 1.1 minimalista (RFC 8010 / 8011, sem dependências externas) ---
def _ipp_attr(tag: int, name: str, value: bytes) -> bytes:
    n = name.encode("ascii")
    return struct.pack(">BH", tag, len(n)) + n + struct.pack(">H", len(value)) + value


def _ipp_parse_response(data: bytes) -> Tuple[int, Dict[str, List[bytes]]]:
    if len(data) < 8:
        raise ValueError("Resposta IPP incompleta")
    _, _, status_code, _ = struct.unpack(">BBHI", data[:8])
    attrs: Dict[str, List[bytes]] = {}
    pos = 8
    current_name = ""

    while pos < len(data):
        tag = data[pos]
        pos += 1
        if tag == 0x03:  # end-of-attributes-tag
            break
        if tag < 0x10:   # delimiter tag (group header)
            continue
        if pos + 2 > len(data):
            break
        nlen = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        name = data[pos : pos + nlen].decode("utf-8", errors="ignore")
        pos += nlen
        if pos + 2 > len(data):
            break
        vlen = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        val = data[pos : pos + vlen]
        pos += vlen
        if name:
            current_name = name
        if current_name:
            attrs.setdefault(current_name, []).append(val)

    return status_code, attrs


def _ipp_post(ip: str, path: str, body: bytes, port: int = 631, timeout: float = 15.0) -> Tuple[int, int, Dict[str, List[bytes]]]:
    conn = http.client.HTTPConnection(ip, port, timeout=timeout)
    try:
        conn.request("POST", path, body=body, headers={"Content-Type": "application/ipp"})
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status != 200:
            return resp.status, -1, {}
        ipp_status, attrs = _ipp_parse_response(raw)
        return resp.status, ipp_status, attrs
    finally:
        conn.close()


def discover_ipp_pdf_support(ip: str, port: int = 631, timeout: float = 5.0) -> Tuple[Optional[str], List[str]]:
    """Descobre o endpoint IPP da impressora e lista os formatos aceitos antes de gastar papel."""
    for path in ("/ipp/print", "/ipp/printer", "/ipp", "/"):
        uri = f"ipp://{ip}:{port}{path}".encode("utf-8")
        req = (
            struct.pack(">BBHI", 1, 1, 0x000B, 1)  # Get-Printer-Attributes
            + b"\x01"
            + _ipp_attr(0x47, "attributes-charset", b"utf-8")
            + _ipp_attr(0x48, "attributes-natural-language", b"en")
            + _ipp_attr(0x45, "printer-uri", uri)
            + _ipp_attr(0x44, "requested-attributes", b"document-format-supported")
            + b"\x03"
        )
        try:
            http_code, ipp_code, attrs = _ipp_post(ip, path, req, port=port, timeout=timeout)
        except OSError:
            return None, []

        if http_code == 200 and 0 <= ipp_code < 0x0400:
            formats = [v.decode("ascii", errors="ignore") for v in attrs.get("document-format-supported", [])]
            return path, formats
    return None, []


def send_pdf_via_ipp(
    ip: str,
    pdf_bytes: bytes,
    job_id: str,
    copies: int = 1,
    duplex: bool = False,
    port: int = 631,
    timeout: float = 20.0,
) -> None:
    path, formats = discover_ipp_pdf_support(ip, port=port)
    if not path:
        raise RuntimeError("Porta IPP (631) não respondeu na impressora. Verifique se IPP está ativo no EWS.")

    if formats and "application/pdf" not in formats:
        raise RuntimeError(
            f"Impressora não aceita PDF direto via IPP. Formatos suportados: {', '.join(formats)}"
        )

    safe_name = "".join(c for c in job_id if c.isalnum() or c in "-_")[:32] or "TOTEMJOB"
    uri = f"ipp://{ip}:{port}{path}".encode("utf-8")
    sides = b"two-sided-long-edge" if duplex else b"one-sided"

    ipp_header = (
        struct.pack(">BBHI", 1, 1, 0x0002, 2)  # Print-Job
        + b"\x01"  # operation-attributes-tag
        + _ipp_attr(0x47, "attributes-charset", b"utf-8")
        + _ipp_attr(0x48, "attributes-natural-language", b"en")
        + _ipp_attr(0x45, "printer-uri", uri)
        + _ipp_attr(0x42, "requesting-user-name", b"totem")
        + _ipp_attr(0x42, "job-name", safe_name.encode("ascii"))
        + _ipp_attr(0x49, "document-format", b"application/pdf")
        + b"\x02"  # job-attributes-tag
        + _ipp_attr(0x21, "copies", struct.pack(">i", max(1, copies)))
        + _ipp_attr(0x44, "sides", sides)
        + b"\x03"  # end-of-attributes-tag
    )

    http_code, ipp_code, attrs = _ipp_post(ip, path, ipp_header + pdf_bytes, port=port, timeout=timeout)
    if http_code != 200 or ipp_code >= 0x0400:
        msg = ""
        if "status-message" in attrs and attrs["status-message"]:
            msg = attrs["status-message"][0].decode("utf-8", errors="ignore")
        raise RuntimeError(f"IPP recusou o job (HTTP {http_code}, IPP 0x{ipp_code:04X}) {msg}".strip())


def send_raw_9100_pure_pdf(ip: str, pdf_bytes: bytes, port: int = 9100, timeout: float = 15.0) -> None:
    """Envia PDF puro sem PJL para o SmartSwitch da Lexmark detectar %PDF- automaticamente."""
    with socket.create_connection((ip, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(pdf_bytes)


def print_pdf_and_audit(
    ip: str,
    pdf_path: str,
    expected_pages: int,
    copies: int = 1,
    duplex: bool = False,
    job_id: str = "TEST001",
    community: str = "public",
    protocol: str = "ipp",
    poll_interval: float = 1.5,
    timeout_seconds: float = 90.0,
) -> PrintAuditResult:
    expected_delta = expected_pages * copies

    pdf_bytes = Path(pdf_path).read_bytes()
    if not pdf_bytes.lstrip().startswith(b"%PDF-"):
        return PrintAuditResult(
            status="PREFLIGHT_BLOCKED",
            message="Arquivo selecionado não é um PDF válido (cabeçalho %PDF- ausente).",
            expected_delta=expected_delta,
        )

    # 1. Preflight SNMP antes de tocar no papel
    pre = read_printer_snapshot(ip, community=community)
    if not pre.can_accept_job or pre.life_count is None:
        return PrintAuditResult(
            status="PREFLIGHT_BLOCKED",
            message=f"Bloqueado no preflight: {pre.block_reason}",
            count_before=pre.life_count,
            expected_delta=expected_delta,
        )

    count_before = pre.life_count

    # 2. Envio pelo protocolo escolhido
    try:
        if protocol == "raw9100":
            send_raw_9100_pure_pdf(ip, pdf_bytes)
        else:
            send_pdf_via_ipp(ip, pdf_bytes, job_id=job_id, copies=copies, duplex=duplex)
    except Exception as exc:
        return PrintAuditResult(
            status="SEND_ERROR",
            message=f"Falha ao enviar ({protocol}): {exc}",
            count_before=count_before,
            expected_delta=expected_delta,
        )

    # 3. Auditoria física em loop fechado
    deadline = time.monotonic() + timeout_seconds
    last_count = count_before

    while time.monotonic() < deadline:
        time.sleep(poll_interval)
        snap = read_printer_snapshot(ip, community=community)

        if not snap.online:
            return PrintAuditResult(
                status="PRINTER_FAULT",
                message=f"Impressora perdeu comunicação durante o job: {snap.block_reason}",
                count_before=count_before,
                count_after=last_count,
                expected_delta=expected_delta,
                actual_delta=last_count - count_before,
            )

        if snap.life_count is not None:
            last_count = snap.life_count

        actual_delta = last_count - count_before

        blocking = [f for f in snap.error_flags if f in BLOCKING_ERRORS]
        if blocking or snap.critical_alerts:
            return PrintAuditResult(
                status="PRINTER_FAULT",
                message=f"Falha física no meio do job: flags={blocking}, alertas={snap.critical_alerts}",
                count_before=count_before,
                count_after=last_count,
                expected_delta=expected_delta,
                actual_delta=actual_delta,
            )

        if actual_delta >= expected_delta and snap.status == "idle":
            return PrintAuditResult(
                status="SUCCESS",
                message="Impressão confirmada fisicamente pelo contador do motor.",
                count_before=count_before,
                count_after=last_count,
                expected_delta=expected_delta,
                actual_delta=actual_delta,
            )

    return PrintAuditResult(
        status="TIMEOUT",
        message=f"Tempo esgotado ({timeout_seconds}s). Saiu {last_count - count_before} de {expected_delta} páginas.",
        count_before=count_before,
        count_after=last_count,
        expected_delta=expected_delta,
        actual_delta=last_count - count_before,
    )