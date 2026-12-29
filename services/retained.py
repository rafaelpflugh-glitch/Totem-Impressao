"""Pedido parado na impressora (sem papel, atolado, tampa aberta, cabo solto).

O trabalho continua na memória da máquina e sai quando alguém recoloca o papel. Estornar nesse
momento daria impressão de graça, então o pedido fica RETAINED até a própria impressora provar
o que aconteceu:
  * o contador completou           -> as folhas saíram: COMPLETED
  * a impressora foi reiniciada    -> a fila foi apagada: estorna o que faltou
  * pronta e parada por 60 s       -> não há nada na fila: estorna o que faltou
Se nada disso acontecer sozinho, o sistema reinicia a impressora pela rede (quando configurado)
e, em último caso, devolve o dinheiro após RETAINED_MAX_MINUTES.
"""
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Tuple

import alerts
import database as db
from config import RETAINED_IDLE_CONFIRM_S, RETAINED_MAX_MINUTES, RETAINED_RESET_AFTER_MINUTES
from logger import get_logger
from services.maintenance import trip_circuit_breaker
from services.print_worker import calc_proportional_refund, expected_counter_delta, refund_job
from snmp_monitor import PrinterSnapshot, restart_printer

logger = get_logger(__name__)
_idle_since: Dict[str, Tuple[int, float]] = {}
_reset_tried: Dict[str, float] = {}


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


def _minutes_since_sent(job: Dict[str, Any]) -> float:
    return (datetime.now() - datetime.strptime(job["sent_at"], "%Y-%m-%d %H:%M:%S")).total_seconds() / 60


def _try_remote_reset(job: Dict[str, Any], settings: Dict[str, str]) -> None:
    community = settings.get("snmp_write_community", "").strip()
    last = _reset_tried.get(job["id"])
    if not community or _minutes_since_sent(job) < RETAINED_RESET_AFTER_MINUTES:
        return
    if last is not None and time.monotonic() - last < 1800:
        return
    _reset_tried[job["id"]] = time.monotonic()
    ok = restart_printer(settings["printer_ip"].strip(), community)
    logger.warning("job=%s reinício remoto da impressora: %s", job["id"], "aceito" if ok else "recusado")


def resolve_retained(snap: PrinterSnapshot) -> int:
    """Chamado pelo watchdog com uma leitura SNMP recente. Retorna quantos seguem pendentes."""
    pending = 0
    for job in retained_jobs():
        if job.get("count_before") is None or not job.get("sent_at"):
            pending += 1
            continue
        settings = db.get_settings()
        expected = expected_counter_delta(job, settings)
        timed_out = _minutes_since_sent(job) >= RETAINED_MAX_MINUTES
        # Impressora fora do ar: vale a última contagem conhecida
        counter = snap.life_count if snap.online and snap.life_count is not None else job.get("count_after")
        if (not snap.online or snap.life_count is None) and not timed_out:
            pending += 1
            continue
        delta = max(0, int(counter if counter is not None else job["count_before"]) - int(job["count_before"]))
        fields = {"count_after": counter, "actual_delta": delta}

        if delta >= expected:
            if snap.online and snap.status == "printing" and not timed_out:
                pending += 1  # a folha interrompida também conta: espera a última sair
                continue
            if db.update_job_if_status(
                job["id"], "RETAINED", status="COMPLETED", message="Folhas restantes saíram após a parada.", **fields
            ):
                logger.info("job=%s retido concluído pelo contador (+%d)", job["id"], delta)
                _close(job["id"], snap)
            continue

        why = (_queue_was_cleared(job, snap) if snap.online else "") or ("prazo máximo de espera" if timed_out else "")
        if not why:
            _try_remote_reset(job, settings)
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
    _reset_tried.pop(job_id, None)
    if snap.life_count is not None:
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
        "⏸️ Impressora parou no meio de um pedido",
        "Confira papel, bandeja, tampa e folha presa: ao arrumar, as folhas restantes saem sozinhas. "
        "Se não resolver, desligue e ligue a impressora. O cliente recebe de volta o que não sair.",
        force=True,
        to_store=True,
    )
    trip_circuit_breaker(res.count_after)
