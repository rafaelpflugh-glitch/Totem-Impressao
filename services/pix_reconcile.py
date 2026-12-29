"""Conciliação Pix: confirma pagamentos mesmo sem webhook e com o app do cliente fechado."""
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Set

import database as db
from config import (
    PIX_LATE_CHECK_INTERVAL_S,
    PIX_LATE_FAST_MINUTES,
    PIX_LATE_SLOW_INTERVAL_S,
    PIX_LATE_WINDOW_MINUTES,
    PIX_RECONCILE_INTERVAL_S,
)
from logger import get_logger
from pix_gateway import get_pix_gateway, settings_for_job
from services.autonomy import retry_failed_refunds
from services.maintenance import cleanup_job_files
from services.print_worker import _trigger_print_if_unclaimed
from services.state import _last_pix_check, live_state, resolve_runtime

logger = get_logger(__name__)
_closed_at_bank: Set[str] = set()


def check_payment(job: Dict[str, Any], origin: str, min_interval: float = 0.0) -> str:
    """Consulta o gateway que criou a cobrança e libera (ou estorna) se já foi paga."""
    job_id = job["id"]
    settings = settings_for_job(db.get_settings(), job)
    if not job.get("pix_txid") or settings.get("pix_mode", "MOCK").upper() == "MOCK":
        return "pending"
    now = time.monotonic()
    last = _last_pix_check.get(job_id)
    if last is not None and now - last < min_interval:
        return "pending"
    if len(_last_pix_check) > 5000:
        _last_pix_check.clear()
    _last_pix_check[job_id] = now
    try:
        st = resolve_runtime("get_pix_gateway", get_pix_gateway)(settings).check_status(job["pix_txid"])
    except Exception as exc:
        logger.warning("job=%s falha ao consultar Pix (%s): %s", job_id, origin, exc)
        return "error"
    if st.state == "approved":
        logger.info("job=%s Pix aprovado (%s)", job_id, origin)
        _trigger_print_if_unclaimed(job_id, f"Pix aprovado ({origin}).", e2e_id=st.e2e_id)
    return st.state


def _age_minutes(job: Dict[str, Any]) -> float:
    return (datetime.now() - datetime.strptime(job["updated_at"], "%Y-%m-%d %H:%M:%S")) / timedelta(minutes=1)


def reconcile_once() -> None:
    try:
        expire_minutes = max(2, int(db.get_setting("pix_expire_minutes", "10") or 10))
    except ValueError:
        expire_minutes = 10

    for job in db.get_jobs_by_status("AWAITING_PAYMENT"):
        stale = _age_minutes(job) >= expire_minutes
        live_state["beat_reconcile"] = time.monotonic()
        # Última consulta obrigatória antes de expirar: quem pagou no fim do prazo imprime
        state = check_payment(job, "conciliação", 0.0 if stale else PIX_RECONCILE_INTERVAL_S - 1)
        if stale and state != "approved" and db.expire_job(job["id"]):
            cleanup_job_files(job["id"])

    for job in db.get_jobs_by_status("EXPIRED", PIX_LATE_WINDOW_MINUTES):
        if job["id"] in _closed_at_bank:
            continue
        live_state["beat_reconcile"] = time.monotonic()
        recent = _age_minutes(job) < PIX_LATE_FAST_MINUTES
        state = check_payment(
            job, "pagamento atrasado", PIX_LATE_CHECK_INTERVAL_S if recent else PIX_LATE_SLOW_INTERVAL_S
        )
        if state in ("cancelled", "rejected"):
            _closed_at_bank.add(job["id"])


def reconcile_loop() -> None:
    while True:
        try:
            live_state["beat_reconcile"] = time.monotonic()
            reconcile_once()
            retry_failed_refunds()
        except Exception:
            logger.exception("Erro na conciliação Pix")
        time.sleep(PIX_RECONCILE_INTERVAL_S)
