import threading
import time
from datetime import datetime
from typing import Dict, Optional

import alerts
import database as db
from config import (
    BACKUPS_DIR,
    BACKUPS_TO_KEEP,
    BREAKER_COOLDOWN_MINUTES,
    CIRCUIT_BREAKER_FAILURES,
    CIRCUIT_BREAKER_WINDOW_MINUTES,
    CLEANUP_MIN_MINUTES,
)
from logger import get_logger
from services.state import get_tmp_dir, is_maintenance_active

logger = get_logger(__name__)
_last_cleanup: float = 0.0


def run_startup_recovery() -> int:
    """Inicializa banco e encaminha pedidos interrompidos por queda (estorno ou conferência automática)."""
    db.init_db()
    recovered = db.recover_stuck_jobs()
    if recovered:
        logger.warning("Reinício: %d pedido(s) interrompido(s) em tratamento automático.", recovered)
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
    trips = db.count_breaker_trips()
    alerts.send_alert(
        "circuit_breaker",
        "🛑 Totem pausado por falhas seguidas",
        f"{failures} pedidos seguidos falharam. Ele volta sozinho em {_breaker_cooldown(trips)} min "
        "se a impressora estiver pronta."
        + (" Já é a 3ª pausa em 24 h: provavelmente precisa de visita técnica." if trips >= 3 else ""),
        force=True,
    )
    return True


def _breaker_cooldown(trips: int) -> int:
    return BREAKER_COOLDOWN_MINUTES[min(max(trips, 1), len(BREAKER_COOLDOWN_MINUTES)) - 1]


def maybe_resume_after_breaker(ready: bool, counter: Optional[int]) -> bool:
    """Encerra só a pausa automática; manutenção ligada por uma pessoa nunca é encerrada aqui."""
    active = db.get_active_maintenance()
    if not ready or not active or active["reason"] != "FALHAS_SEGUIDAS":
        return False
    started = datetime.strptime(active["started_at"], "%Y-%m-%d %H:%M:%S")
    if (datetime.now() - started).total_seconds() < _breaker_cooldown(db.count_breaker_trips()) * 60:
        return False
    set_maintenance(False, "", db.get_settings(), counter)
    logger.info("Totem retomado automaticamente após a pausa por falhas")
    alerts.send_alert("circuit_resume", "✅ Totem voltou a atender", "Impressora pronta novamente.", force=True)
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
