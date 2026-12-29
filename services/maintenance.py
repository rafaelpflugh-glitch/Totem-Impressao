import threading
import time
from datetime import datetime
from typing import Dict, Optional

import alerts
import database as db
from config import (
    BACKUPS_DIR,
    BACKUPS_TO_KEEP,
    CIRCUIT_BREAKER_FAILURES,
    CIRCUIT_BREAKER_WINDOW_MINUTES,
    CLEANUP_MIN_MINUTES,
)
from logger import get_logger
from services.state import get_tmp_dir, is_maintenance_active

logger = get_logger(__name__)
_last_cleanup: float = 0.0


def run_startup_recovery() -> int:
    """Inicializa banco e marca jobs presos em PAID/PRINTING após queda como PENDING_AUDIT."""
    from services.print_worker import refund_job

    db.init_db()
    # Pago mas nunca enviado à impressora: o cliente já foi embora, devolve por inteiro
    for job in db.get_jobs_by_status("PAID"):
        if db.update_job_if_status(job["id"], "PAID", status="REFUNDING"):
            threading.Thread(
                target=refund_job,
                args=(job, float(job["amount"]), "RESTART_BEFORE_PRINT", "Servidor reiniciado antes da impressão"),
                daemon=True,
            ).start()
    recovered = db.recover_stuck_jobs()
    if recovered:
        logger.warning("Startup recovery marcou %d job(s) preso(s) como PENDING_AUDIT.", recovered)
        alerts.send_alert(
            "startup_recovery",
            "🚨 Pedidos pagos interrompidos por reinício",
            f"{recovered} pedido(s) aguardam decisão em /admin > Histórico (entregue ou estornar).",
            force=True,
        )
    return recovered


def cleanup_job_files(job_id: str) -> None:
    tmp_dir = get_tmp_dir()
    for suffix in ("_orig.pdf", "_print.pdf"):
        p = tmp_dir / f"{job_id}{suffix}"
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass


def _cleanup_expired_files() -> None:
    global _last_cleanup
    now = time.time()
    if now - _last_cleanup < 60:
        return
    _last_cleanup = now
    try:
        exp_mins = int(db.get_setting("pix_expire_minutes", "10") or 10)
    except ValueError:
        exp_mins = 10
    ttl_seconds = max(CLEANUP_MIN_MINUTES * 60, (exp_mins + 5) * 60)
    tmp_dir = get_tmp_dir()
    for f in [*tmp_dir.glob("*.pdf"), *tmp_dir.glob("*.ps")]:
        try:
            if now - f.stat().st_mtime <= ttl_seconds:
                continue
            # Nunca remove arquivo de pedido atualmente pago ou imprimindo
            stem = f.stem
            jid = stem.replace("_orig", "").replace("_print", "")
            job = db.get_job(jid) if jid else None
            if job and job.get("status") in ("PAID", "PRINTING"):
                continue
            f.unlink()
        except OSError:
            pass


def set_maintenance(enable: bool, reason: str, settings: Dict[str, str], counter: Optional[int]) -> None:
    active = db.get_active_maintenance()
    if enable and not active:
        db.start_maintenance(settings["machine_id"], reason[:60], counter)
    elif not enable and active:
        db.finish_maintenance(int(active["id"]), counter)
    db.update_settings(
        {"maintenance_mode": "1" if enable else "0", "machine_mode": "MAINTENANCE" if enable else "ONLINE"}
    )


def trip_circuit_breaker(counter: Optional[int]) -> bool:
    """Falhas físicas em série: pausa as vendas em vez de continuar cobrando e estornando."""
    settings = db.get_settings()
    if is_maintenance_active(settings):
        return False
    failures = db.count_recent_print_failures(CIRCUIT_BREAKER_WINDOW_MINUTES, CIRCUIT_BREAKER_FAILURES)
    if failures < CIRCUIT_BREAKER_FAILURES:
        return False
    set_maintenance(True, "FALHAS_SEGUIDAS", settings, counter)
    logger.error("Totem pausado: %d falhas físicas seguidas", failures)
    alerts.send_alert(
        "circuit_breaker",
        "🛑 Totem pausado automaticamente",
        f"{failures} pedidos seguidos falharam na impressora. Verifique a máquina e encerre a manutenção no /admin.",
        force=True,
    )
    return True


_backup_lock = threading.Lock()


def maybe_daily_backup() -> bool:
    """Uma cópia do banco por dia em backups/, mantendo as mais recentes."""
    target = BACKUPS_DIR / f"totem_{datetime.now():%Y-%m-%d}.db"
    if target.exists() or not _backup_lock.acquire(blocking=False):
        return False
    try:
        db.backup_to(target)
        for old in sorted(BACKUPS_DIR.glob("totem_????-??-??.db"))[:-BACKUPS_TO_KEEP]:
            old.unlink(missing_ok=True)
        return True
    finally:
        _backup_lock.release()
