"""Pedido parado na impressora (sem papel, atolado, tampa aberta, cabo solto).

O trabalho continua na memória da máquina e sai quando alguém recoloca o papel. Estornar nesse
momento daria impressão de graça, então o pedido fica RETAINED até a própria impressora provar
o que aconteceu:
  * o contador completou           -> as folhas saíram: COMPLETED
  * a impressora foi reiniciada    -> a fila foi apagada: estorna o que faltou
  * pronta e parada por 60 s       -> não há nada na fila: estorna o que faltou
"""
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Tuple

import alerts
import database as db
from config import RETAINED_IDLE_CONFIRM_S
from logger import get_logger
from services.maintenance import trip_circuit_breaker
from services.print_worker import calc_proportional_refund, expected_counter_delta, refund_job
from snmp_monitor import PrinterSnapshot

logger = get_logger(__name__)
_idle_since: Dict[str, Tuple[int, float]] = {}


def retained_jobs() -> List[Dict[str, Any]]:
    return db.get_jobs_by_status("RETAINED")


def _queue_was_cleared(job: Dict[str, Any], snap: PrinterSnapshot) -> str:
    sent = datetime.strptime(job["sent_at"], "%Y-%m-%d %H:%M:%S")
    elapsed = (datetime.now() - sent).total_seconds()
    if snap.uptime_seconds is not None and snap.uptime_seconds < elapsed - 5:
        # Espera a máquina terminar de ligar para ler o contador já estável
        return "impressora reiniciada" if snap.status == "idle" else ""

    if snap.status != "idle" or not snap.can_accept_job:
        _idle_since.pop(job["id"], None)
        return ""
    count, since = _idle_since.get(job["id"], (None, 0.0))
    if count != snap.life_count:
        _idle_since[job["id"]] = (snap.life_count, time.monotonic())
        return ""
    return "fila da impressora vazia" if time.monotonic() - since >= RETAINED_IDLE_CONFIRM_S else ""


def resolve_retained(snap: PrinterSnapshot) -> int:
    """Chamado pelo watchdog com uma leitura SNMP recente. Retorna quantos seguem pendentes."""
    pending = 0
    for job in retained_jobs():
        if not snap.online or snap.life_count is None or job.get("count_before") is None or not job.get("sent_at"):
            pending += 1
            continue
        expected = expected_counter_delta(job, db.get_settings())
        delta = max(0, snap.life_count - int(job["count_before"]))
        fields = {"count_after": snap.life_count, "actual_delta": delta}

        if delta >= expected:
            if db.update_job_if_status(
                job["id"], "RETAINED", status="COMPLETED", message="Folhas restantes saíram após a parada.", **fields
            ):
                logger.info("job=%s retido concluído pelo contador (+%d)", job["id"], delta)
                _close(job["id"], snap)
            continue

        why = _queue_was_cleared(job, snap)
        if not why:
            pending += 1
            continue
        # Trava atômica: painel e watchdog nunca estornam o mesmo pedido
        if db.update_job_if_status(job["id"], "RETAINED", status="REFUNDING", **fields):
            _close(job["id"], snap)
            amount = calc_proportional_refund(float(job["amount"]), expected, delta)
            note = f"Saíram {delta} de {expected} ({why})"
            threading.Thread(target=refund_job, args=(job, amount, "RETAINED_CLEARED", note), daemon=True).start()
    return pending


def _close(job_id: str, snap: PrinterSnapshot) -> None:
    _idle_since.pop(job_id, None)
    db.update_settings({"last_audited_counter": snap.life_count})


def hold_job(job: Dict[str, Any], res: Any) -> None:
    db.update_job(
        job["id"],
        status="RETAINED",
        count_before=res.count_before,
        count_after=res.count_after,
        actual_delta=res.actual_delta,
        message=res.message,
    )
    logger.warning("job=%s RETAINED: %s", job["id"], res.message)
    alerts.send_alert(
        f"retained_{job['id']}",
        "⏸️ Pedido parado na impressora",
        f"Pedido #{job['id']} (R$ {float(job['amount']):.2f}): {res.message} "
        "Resolva a máquina e as folhas restantes saem sozinhas. Se não der, desligue e ligue a "
        "impressora: a fila é apagada e o que faltou é estornado automaticamente.",
        force=True,
    )
    trip_circuit_breaker(res.count_after)
