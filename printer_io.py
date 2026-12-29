import io
import os
import shutil
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Set

from PIL import Image, ImageStat

from config import (
    FINAL_CONFIRM_DELAY_SECONDS,
    GS_TIMEOUT_SECONDS,
    POLL_INTERVAL_SECONDS,
    RECOVERABLE_PRINTER_TIMEOUT_S,
    SEND_BUFFER_BYTES,
    SEND_MAX_S,
    SEND_STALL_TIMEOUT_S,
    SNMP_POST_IDLE_SETTLE_S,
    WARMUP_EXTENSION_S,
)
from logger import get_logger
from snmp_monitor import read_printer_snapshot

logger = get_logger(__name__)

# Flags recuperáveis fisicamente pelo cliente/lojista durante o job
RECOVERABLE_FLAGS: Set[str] = {
    "doorOpen",
    "inputTrayMissing",
    "inputTrayEmpty",
    "noPaper",
    "outputFull",
}
# Flags fatais que exigem intervenção técnica imediata
FATAL_BLOCKING_FLAGS: Set[str] = {
    "jammed",
    "noToner",
    "markerSupplyMissing",
    "serviceRequested",
}

# Aliases mantidos para compatibilidade com patches em testes unitários
RECOVERY_BUDGET_SECONDS = RECOVERABLE_PRINTER_TIMEOUT_S
IDLE_SETTLE_SECONDS = SNMP_POST_IDLE_SETTLE_S
MAX_WARMUP_EXTENSION_SECONDS = WARMUP_EXTENSION_S


@dataclass
class PrintAuditResult:
    # queue_clear=False: pode haver folhas esperando na memória da impressora (não estornar ainda)
    status: str  # SUCCESS | JAM_OR_ERROR | COUNTER_MISMATCH | SEND_ERROR | PRINTER_BLOCKED | PENDING_AUDIT
    message: str
    count_before: Optional[int] = None
    count_after: Optional[int] = None
    actual_delta: int = 0
    queue_clear: bool = True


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


def _convert_pdf_to_ps(pdf_path: Path, dst_ps: Path, color_mode: str = "bw") -> None:
    gs = find_ghostscript()
    if not gs:
        raise RuntimeError("Ghostscript nao encontrado no sistema.")

    is_color = (color_mode or "bw").lower() == "color"
    color_flags = (
        [
            "-sColorConversionStrategy=sRGB",
            "-dProcessColorModel=/DeviceRGB",
        ]
        if is_color
        else [
            "-sColorConversionStrategy=Gray",
            "-dProcessColorModel=/DeviceGray",
        ]
    )

    cmd = [
        gs,
        "-dNOPAUSE",
        "-dBATCH",
        "-dSAFER",
        "-sDEVICE=ps2write",
        "-r600",
        *color_flags,
        "-dDownsampleColorImages=false",
        "-dDownsampleGrayImages=false",
        "-dDownsampleMonoImages=false",
        "-dJPEGQ=95",
        "-dMaxBitmap=67108864",
        "-sPAPERSIZE=a4",
        "-dFIXEDMEDIA",
        "-dPDFFitPage",
        f"-sOutputFile={dst_ps}",
        str(pdf_path),
    ]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=GS_TIMEOUT_SECONDS)
    if proc.returncode != 0 or not dst_ps.exists() or dst_ps.stat().st_size == 0:
        err = (proc.stderr or proc.stdout or "erro desconhecido").strip()
        raise RuntimeError(f"Ghostscript falhou ao gerar PostScript: {err[:220]}")


class PartialSendError(RuntimeError):
    """A conexão caiu depois que parte do trabalho já tinha ido para a impressora."""


def _send_raw_9100(ip: str, payload: bytes, copies: int = 1, timeout: float = 45.0) -> None:
    total = max(1, int(copies))
    for idx in range(total):
        connected = False
        try:
            with socket.create_connection((ip, 9100), timeout=timeout) as sock:
                connected = True
                # sendall() conta o tempo total e cortaria no meio um arquivo grande em conexão lenta
                sock.settimeout(SEND_STALL_TIMEOUT_S)
                # Sem este limite, megabytes ficam na fila do sistema e a conferência do contador
                # começa (e pode estornar) antes de o arquivo chegar à impressora
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SEND_BUFFER_BYTES)
                deadline = time.monotonic() + SEND_MAX_S
                pending = memoryview(payload)
                while pending:
                    if time.monotonic() > deadline:
                        raise socket.timeout("envio lento demais")
                    pending = pending[sock.send(pending[:65536]):]
        except OSError as exc:
            if connected or idx > 0:
                raise PartialSendError(f"cópia {idx + 1} de {total}: {exc}") from exc
            raise
        if idx + 1 < total:
            time.sleep(0.4)


def preflight_pdf(pdf_path: Path) -> Optional[list]:
    """Renderiza em baixa resolução ANTES de cobrar. Devolve a cobertura de toner (%) por página.

    Também garante que o arquivo é imprimível: melhor recusar agora do que estornar depois.
    """
    gs = find_ghostscript()
    if not gs:
        return None
    with tempfile.TemporaryDirectory(prefix="totem_pf_", dir=pdf_path.parent) as td:
        proc = subprocess.run(
            [gs, "-dNOPAUSE", "-dBATCH", "-dSAFER", "-q", "-sDEVICE=pgmraw", "-r24",
             "-sPAPERSIZE=a4", "-dFIXEDMEDIA", "-dPDFFitPage", "-dMaxBitmap=67108864",
             f"-sOutputFile={Path(td) / 'p%04d.pgm'}", str(pdf_path)],
            capture_output=True, text=True, timeout=GS_TIMEOUT_SECONDS,
        )
        files = sorted(Path(td).glob("*.pgm"))
        if proc.returncode != 0 or not files:
            raise RuntimeError(f"Ghostscript recusou o arquivo: {(proc.stderr or proc.stdout or '')[:200]}")
        coverage = []
        for item in files:
            # Da memória: o Pillow mapeia PGM em disco e o Windows não deixaria apagar o arquivo
            with Image.open(io.BytesIO(item.read_bytes())) as img:
                coverage.append(round(100.0 * (1 - ImageStat.Stat(img.convert("L")).mean[0] / 255.0), 1))
        return coverage


def _wrap_pjl(
    body: bytes,
    language: str,
    job_name: str,
    duplex: bool,
    color_mode: str = "bw",
) -> bytes:
    uel = "\x1b%-12345X"
    safe_name = "".join(c for c in job_name if c.isalnum() or c in "-_")[:24] or "TOTEM"
    duplex_cmd = (
        "@PJL SET DUPLEX=ON\r\n@PJL SET BINDING=LONGEDGE\r\n"
        if duplex
        else "@PJL SET DUPLEX=OFF\r\n"
    )
    render_cmd = (
        "@PJL SET RENDERMODE=COLOR\r\n"
        if (color_mode or "bw").lower() == "color"
        else "@PJL SET RENDERMODE=GRAYSCALE\r\n"
    )
    header = (
        uel
        + f'@PJL JOB NAME="{safe_name}"\r\n'
        + "@PJL SET ECONOMODE=OFF\r\n"
        + "@PJL SET RESOLUTION=600\r\n"
        + "@PJL SET LIMAGEENHANCE=ON\r\n"
        + render_cmd
        + duplex_cmd
        + f"@PJL ENTER LANGUAGE={language}\r\n"
    ).encode("ascii")
    footer = (
        uel
        + f'@PJL EOJ NAME="{safe_name}"\r\n'
        + uel
    ).encode("ascii")
    return header + body + footer


def _describe_recoverable_flags(flags: Set[str], remaining_sec: int) -> str:
    rem = max(1, int(remaining_sec))
    if flags & {"noPaper", "inputTrayEmpty"}:
        return f"Sem papel na bandeja — aguardando reposição ({rem}s)..."
    if "inputTrayMissing" in flags:
        return f"Gaveta de papel aberta — feche a gaveta para continuar ({rem}s)..."
    if "doorOpen" in flags:
        return f"Tampa da impressora aberta — feche a tampa para continuar ({rem}s)..."
    if "outputFull" in flags:
        return f"Bandeja de saída cheia — retire as folhas para continuar ({rem}s)..."
    return f"Aguardando recuperação física ({', '.join(sorted(flags))})..."


def print_pdf_and_audit(
    ip: str,
    pdf_path: str,
    expected_pages: int = 1,
    copies: int = 1,
    duplex: bool = False,
    color_mode: str = "bw",
    job_id: str = "",
    community: str = "public",
    protocol: str = "ipp",
    timeout_seconds: float = 120.0,
    duplex_counter_mode: str = "per_face",
    on_progress: Optional[Callable[[str], None]] = None,
    on_recoverable_alert: Optional[Callable[[Set[str]], None]] = None,
    on_sending: Optional[Callable[[Optional[int]], None]] = None,
    **kwargs: Any,
) -> PrintAuditResult:
    def _emit_progress(msg: str) -> None:
        if on_progress:
            try:
                on_progress(msg)
            except Exception:
                pass

    src_pdf = Path(pdf_path)
    if not src_pdf.is_file():
        return PrintAuditResult(status="SEND_ERROR", message="Arquivo PDF ausente para envio.")

    snap_before = read_printer_snapshot(ip=ip, community=community)
    # Se acabou de sair um job da fila e a máquina ainda está encerrando/aquecendo, aguarda até 15s
    if not snap_before.can_accept_job and snap_before.online and snap_before.status in ("printing", "warmup") and not snap_before.error_flags:
        _emit_progress("Aguardando impressora finalizar tarefa anterior...")
        wait_until = time.monotonic() + 15.0
        while time.monotonic() < wait_until and not snap_before.can_accept_job:
            time.sleep(POLL_INTERVAL_SECONDS)
            snap_before = read_printer_snapshot(ip=ip, community=community)
            if snap_before.error_flags or not snap_before.online:
                break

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

    norm_color = "color" if (color_mode or "bw").lower() == "color" else "bw"
    color_label = "Colorido" if norm_color == "color" else "P&B"
    tmp_ps: Optional[Path] = None
    mode_used = f"PostScript 600DPI {color_label} (Ghostscript)"

    _emit_progress("Preparando e enviando arquivo para a impressora...")
    try:
        if find_ghostscript():
            fd, ps_name = tempfile.mkstemp(prefix=f"totem_{job_id}_", suffix=".ps", dir=src_pdf.parent)
            os.close(fd)
            tmp_ps = Path(ps_name)
            _convert_pdf_to_ps(src_pdf, tmp_ps, color_mode=norm_color)
            payload = _wrap_pjl(
                tmp_ps.read_bytes(),
                "POSTSCRIPT",
                job_id or "TOTEM",
                duplex=duplex,
                color_mode=norm_color,
            )
            if on_sending:
                on_sending(count_before)
            _send_raw_9100(ip, payload, copies=copies)
        else:
            mode_used = f"PDF + PJL {color_label} (sem Ghostscript)"
            payload = _wrap_pjl(
                src_pdf.read_bytes(),
                "PDF",
                job_id or "TOTEM",
                duplex=duplex,
                color_mode=norm_color,
            )
            if on_sending:
                on_sending(count_before)
            _send_raw_9100(ip, payload, copies=copies)
    except PartialSendError as exc:
        # Folhas ainda podem sair: segue para a auditoria e estorna só o que o contador não registrar
        logger.warning("job=%s envio interrompido, auditando pelo contador: %s", job_id, exc)
    except Exception as exc:
        logger.error("job=%s falha envio (%s): %s", job_id, mode_used, exc)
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

    now_start = time.monotonic()
    deadline = now_start + max(timeout_seconds, expected_total * 18.0)
    prev_tick = now_start
    last_snap = snap_before
    seen_busy_or_delta = False
    last_delta = 0
    idle_stable_since: Optional[float] = None
    accumulated_recovery = 0.0
    door_opened = False
    warmup_extension_used = 0.0
    recovery_alert_sent: Set[str] = set()
    consecutive_offline = 0
    consecutive_fault = 0

    _emit_progress("Arquivo recebido pela impressora — iniciando impressão...")

    while time.monotonic() < deadline:
        time.sleep(POLL_INTERVAL_SECONDS)
        tick_now = time.monotonic()
        dt = max(0.0, tick_now - prev_tick)
        prev_tick = tick_now

        snap = read_printer_snapshot(ip=ip, community=community)

        if not snap.online:
            consecutive_offline += 1
            if consecutive_offline >= 4:
                last_d = (
                    (last_snap.life_count - count_before)
                    if (last_snap.life_count is not None and count_before is not None)
                    else 0
                )
                logger.warning("job=%s impressora offline após envio -> PENDING_AUDIT (delta=%s)", job_id, max(0, last_d))
                return PrintAuditResult(
                    status="PENDING_AUDIT",
                    message=(
                        "Impressora ficou offline apos envio do trabalho. "
                        "Marcado para auditoria tecnica (sem estorno automatico)."
                    ),
                    count_before=count_before,
                    count_after=last_snap.life_count,
                    actual_delta=max(0, last_d),
                    queue_clear=False,
                )
            continue

        consecutive_offline = 0
        last_snap = snap

        delta = (
            (snap.life_count - count_before)
            if (snap.life_count is not None and count_before is not None)
            else 0
        )

        # Regra anti-fraude: se todas as folhas esperadas ja sairam, retorna SUCCESS antes de qualquer flag
        # Tampa aberta: a folha interrompida sai em branco e também conta, então espera a última sair
        reprinting = door_opened and snap.status == "printing" and not snap.error_flags
        if delta >= expected_total and not reprinting:
            return PrintAuditResult(
                status="SUCCESS",
                message=f"Impresso e auditado via {mode_used} (+{delta} pag.).",
                count_before=count_before,
                count_after=snap.life_count,
                actual_delta=delta,
            )

        # Se o contador avançou desde o último ciclo, reseta o timer de assentamento idle
        if delta > last_delta:
            last_delta = delta
            seen_busy_or_delta = True
            idle_stable_since = None

        err_set = set(snap.error_flags or [])
        fatal_flags = err_set & FATAL_BLOCKING_FLAGS
        recoverable_flags = err_set & RECOVERABLE_FLAGS
        if recoverable_flags:
            # A Lexmark liga serviceRequested junto com falta de papel ou tampa aberta: não é defeito
            fatal_flags.discard("serviceRequested")
        if "doorOpen" in err_set:
            door_opened = True
            # Com a tampa aberta o cartucho desencaixa e ela acusa toner ausente; papel preso continua fatal
            fatal_flags &= {"jammed"}

        if fatal_flags:
            consecutive_fault += 1
            if consecutive_fault >= 2:
                logger.error("job=%s falha física fatal=%s (delta=%s/%s)", job_id, sorted(fatal_flags), max(0, delta), expected_total)
                return PrintAuditResult(
                    status="JAM_OR_ERROR",
                    message=f"Falha fisica detectada durante a impressao: {', '.join(sorted(fatal_flags))}",
                    count_before=count_before,
                    count_after=snap.life_count,
                    actual_delta=max(0, delta),
                    queue_clear=False,
                )
            continue

        consecutive_fault = 0

        if recoverable_flags:
            # Teto ACUMULADO (impede espertinho de ficar abrindo/fechando tampa infinitamente)
            accumulated_recovery += max(dt, POLL_INTERVAL_SECONDS)
            # Estende deadline durante espera de recuperação até o teto do orçamento
            deadline += min(dt, POLL_INTERVAL_SECONDS)
            remaining = int(max(0.0, RECOVERY_BUDGET_SECONDS - accumulated_recovery))
            _emit_progress(_describe_recoverable_flags(recoverable_flags, remaining))

            new_alerts = recoverable_flags - recovery_alert_sent
            if new_alerts and on_recoverable_alert:
                recovery_alert_sent |= new_alerts
                try:
                    on_recoverable_alert(set(new_alerts))
                except Exception:
                    pass

            if accumulated_recovery >= RECOVERY_BUDGET_SECONDS:
                return PrintAuditResult(
                    status="JAM_OR_ERROR",
                    message=(
                        f"Tempo de recuperacao esgotado ({int(RECOVERY_BUDGET_SECONDS)}s): "
                        f"{', '.join(sorted(recoverable_flags))}. "
                        "Verifique se restou trabalho retido na fila da impressora."
                    ),
                    count_before=count_before,
                    count_after=snap.life_count,
                    actual_delta=max(0, delta),
                    queue_clear=False,
                )
            idle_stable_since = None
            continue

        # Warmup / calibração pós-sleep ou pós-fechamento de tampa (comum em coloridas)
        if snap.status == "warmup":
            seen_busy_or_delta = True
            idle_stable_since = None
            _emit_progress("Aquecendo / calibrando impressora...")
            if warmup_extension_used < MAX_WARMUP_EXTENSION_SECONDS:
                ext = min(max(dt, POLL_INTERVAL_SECONDS), MAX_WARMUP_EXTENSION_SECONDS - warmup_extension_used)
                warmup_extension_used += ext
                deadline += ext
            continue

        if snap.status != "idle":
            seen_busy_or_delta = True
            idle_stable_since = None
            if expected_total > 1:
                _emit_progress(f"Imprimindo página {min(expected_total, max(1, delta + 1))} de {expected_total}...")
            else:
                _emit_progress("Imprimindo sua folha agora...")
            continue

        # Status == idle e delta < expected_total: aguarda janela de delay do contador SNMP
        if seen_busy_or_delta:
            if idle_stable_since is None:
                idle_stable_since = tick_now
                _emit_progress("Finalizando e conferindo contador da impressora...")
            elif tick_now - idle_stable_since >= IDLE_SETTLE_SECONDS:
                break

    # Releitura final de confirmação após pequeno respiro (captura delay tardio de MIB SNMP)
    if FINAL_CONFIRM_DELAY_SECONDS > 0:
        time.sleep(FINAL_CONFIRM_DELAY_SECONDS)
    confirm_snap = read_printer_snapshot(ip=ip, community=community)
    if confirm_snap.online and confirm_snap.life_count is not None:
        last_snap = confirm_snap

    final_after = last_snap.life_count
    final_delta = (
        (final_after - count_before)
        if (final_after is not None and count_before is not None)
        else 0
    )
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
        queue_clear=last_snap.online and last_snap.status == "idle" and last_snap.can_accept_job,
    )
