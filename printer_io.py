import os
import shutil
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from snmp_monitor import read_printer_snapshot


@dataclass
class PrintAuditResult:
    status: str  # SUCCESS | JAM_OR_ERROR | COUNTER_MISMATCH | SEND_ERROR | PRINTER_BLOCKED
    message: str
    count_before: Optional[int] = None
    count_after: Optional[int] = None
    actual_delta: int = 0


def find_ghostscript() -> Optional[str]:
    for name in ("gswin64c", "gswin32c", "gs"):
        found = shutil.which(name)
        if found:
            return found

    gs_roots = [
        Path(r"C:\Program Files\gs"),
        Path(r"C:\Program Files (x86)\gs"),
    ]
    for root in gs_roots:
        if root.is_dir():
            for exe in sorted(root.glob("gs*/bin/gswin*c.exe"), reverse=True):
                if exe.is_file():
                    return str(exe)
    return None


def _convert_pdf_to_ps(pdf_path: Path, dst_ps: Path) -> None:
    gs = find_ghostscript()
    if not gs:
        raise RuntimeError("Ghostscript nao encontrado no sistema.")

    cmd = [
        gs,
        "-dNOPAUSE",
        "-dBATCH",
        "-dSAFER",
        "-sDEVICE=ps2write",
        "-r600",
        "-sColorConversionStrategy=Gray",
        "-dProcessColorModel=/DeviceGray",
        "-dDownsampleColorImages=false",
        "-dDownsampleGrayImages=false",
        "-dDownsampleMonoImages=false",
        "-dJPEGQ=95",
        "-sPAPERSIZE=a4",
        "-dFIXEDMEDIA",
        "-dPDFFitPage",
        f"-sOutputFile={dst_ps}",
        str(pdf_path),
    ]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 or not dst_ps.exists() or dst_ps.stat().st_size == 0:
        err = (proc.stderr or proc.stdout or "erro desconhecido").strip()
        raise RuntimeError(f"Ghostscript falhou ao gerar PostScript: {err[:220]}")


def _send_raw_9100(ip: str, payload: bytes, copies: int = 1, timeout: float = 45.0) -> None:
    total = max(1, int(copies))
    for idx in range(total):
        with socket.create_connection((ip, 9100), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(payload)
        if idx + 1 < total:
            time.sleep(0.4)


def _wrap_pjl(body: bytes, language: str, job_name: str, duplex: bool) -> bytes:
    uel = "\x1b%-12345X"
    safe_name = "".join(c for c in job_name if c.isalnum() or c in "-_")[:24] or "TOTEM"
    duplex_cmd = (
        "@PJL SET DUPLEX=ON\r\n@PJL SET BINDING=LONGEDGE\r\n"
        if duplex
        else "@PJL SET DUPLEX=OFF\r\n"
    )
    header = (
        uel
        + f'@PJL JOB NAME="{safe_name}"\r\n'
        + "@PJL SET ECONOMODE=OFF\r\n"
        + "@PJL SET RESOLUTION=600\r\n"
        + "@PJL SET LIMAGEENHANCE=ON\r\n"
        + duplex_cmd
        + f"@PJL ENTER LANGUAGE={language}\r\n"
    ).encode("ascii")
    footer = (
        uel
        + f'@PJL EOJ NAME="{safe_name}"\r\n'
        + uel
    ).encode("ascii")
    return header + body + footer


def print_pdf_and_audit(
    ip: str,
    pdf_path: str,
    expected_pages: int = 1,
    copies: int = 1,
    duplex: bool = False,
    job_id: str = "",
    community: str = "public",
    protocol: str = "ipp",
    timeout_seconds: float = 120.0,
    duplex_counter_mode: str = "per_face",
    **kwargs: Any,
) -> PrintAuditResult:
    src_pdf = Path(pdf_path)
    if not src_pdf.is_file():
        return PrintAuditResult(status="SEND_ERROR", message="Arquivo PDF ausente para envio.")

    snap_before = read_printer_snapshot(ip=ip, community=community)
    if not snap_before.can_accept_job:
        return PrintAuditResult(
            status="PRINTER_BLOCKED",
            message=f"Impressora bloqueada antes do envio: {snap_before.block_reason}",
            count_before=snap_before.life_count,
            count_after=snap_before.life_count,
        )

    count_before = snap_before.life_count
    if duplex and duplex_counter_mode == "per_sheet":
        pages_per_copy = (max(1, int(expected_pages)) + 1) // 2
    else:
        pages_per_copy = max(1, int(expected_pages))
    expected_total = max(1, pages_per_copy * max(1, int(copies)))

    tmp_ps: Optional[Path] = None
    mode_used = "PostScript 600DPI (Ghostscript)"

    try:
        if find_ghostscript():
            fd, ps_name = tempfile.mkstemp(prefix=f"totem_{job_id}_", suffix=".ps")
            os.close(fd)
            tmp_ps = Path(ps_name)
            _convert_pdf_to_ps(src_pdf, tmp_ps)
            payload = _wrap_pjl(tmp_ps.read_bytes(), "POSTSCRIPT", job_id or "TOTEM", duplex=duplex)
            _send_raw_9100(ip, payload, copies=copies)
        else:
            mode_used = "PDF + PJL (sem Ghostscript)"
            payload = _wrap_pjl(src_pdf.read_bytes(), "PDF", job_id or "TOTEM", duplex=duplex)
            _send_raw_9100(ip, payload, copies=copies)
    except Exception as exc:
        return PrintAuditResult(
            status="SEND_ERROR",
            message=f"Falha ao enviar impressao ({mode_used}): {exc}",
            count_before=count_before,
            count_after=count_before,
        )
    finally:
        if tmp_ps and tmp_ps.exists():
            try:
                tmp_ps.unlink()
            except OSError:
                pass

    deadline = time.monotonic() + max(timeout_seconds, expected_total * 15.0)
    last_snap = snap_before
    seen_busy_or_delta = False
    idle_stable_since: Optional[float] = None
    consecutive_offline = 0
    consecutive_fault = 0

    while time.monotonic() < deadline:
        time.sleep(1.5)
        snap = read_printer_snapshot(ip=ip, community=community)

        if not snap.online:
            consecutive_offline += 1
            if consecutive_offline >= 4:
                return PrintAuditResult(
                    status="JAM_OR_ERROR",
                    message="Impressora ficou offline por varios ciclos durante a impressao.",
                    count_before=count_before,
                    count_after=last_snap.life_count,
                )
            continue

        consecutive_offline = 0
        last_snap = snap

        blocking_flags = set(snap.error_flags or []) & {
            "jammed",
            "noPaper",
            "doorOpen",
            "noToner",
            "serviceRequested",
            "inputTrayMissing",
        }
        if blocking_flags:
            consecutive_fault += 1
            if consecutive_fault >= 2:
                delta = (snap.life_count - count_before) if (snap.life_count is not None and count_before is not None) else 0
                return PrintAuditResult(
                    status="JAM_OR_ERROR",
                    message=f"Falha fisica detectada durante a impressao: {', '.join(sorted(blocking_flags))}",
                    count_before=count_before,
                    count_after=snap.life_count,
                    actual_delta=max(0, delta),
                )
            continue

        consecutive_fault = 0
        delta = (snap.life_count - count_before) if (snap.life_count is not None and count_before is not None) else 0
        if delta > 0 or snap.status != "idle":
            seen_busy_or_delta = True

        if snap.status == "idle" and seen_busy_or_delta:
            if delta >= expected_total:
                return PrintAuditResult(
                    status="SUCCESS",
                    message=f"Impresso e auditado via {mode_used} (+{delta} pag.).",
                    count_before=count_before,
                    count_after=snap.life_count,
                    actual_delta=delta,
                )
            if idle_stable_since is None:
                idle_stable_since = time.monotonic()
            elif time.monotonic() - idle_stable_since >= 8.0:
                break
        else:
            idle_stable_since = None

    final_after = last_snap.life_count
    final_delta = (final_after - count_before) if (final_after is not None and count_before is not None) else 0
    if final_delta >= expected_total:
        return PrintAuditResult(
            status="SUCCESS",
            message=f"Impresso e auditado via {mode_used} (+{final_delta} pag.).",
            count_before=count_before,
            count_after=final_after,
            actual_delta=final_delta,
        )

    return PrintAuditResult(
        status="COUNTER_MISMATCH",
        message=f"Esperado +{expected_total} pag., mas o contador subiu +{final_delta} ({mode_used}).",
        count_before=count_before,
        count_after=final_after,
        actual_delta=max(0, final_delta),
    )