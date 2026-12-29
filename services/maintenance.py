import time

import alerts
import database as db
from config import CLEANUP_MIN_MINUTES
from logger import get_logger
from services.state import get_tmp_dir

logger = get_logger(__name__)
_last_cleanup: float = 0.0


def run_startup_recovery() -> int:
    """Inicializa banco e marca jobs presos em PAID/PRINTING após queda como PENDING_AUDIT."""
    db.init_db()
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
