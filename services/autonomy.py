"""Rotinas que evitam visita técnica: repetem, procuram, avisam quem resolve e retomam."""
import threading
import time
from datetime import datetime
from typing import Dict, Optional

import requests

import alerts
import database as db
from config import (
    BLOCKED_ALERT_AFTER_S,
    HEARTBEAT_INTERVAL_S,
    PRINTER_SEARCH_INTERVAL_S,
    REFUND_RETRY_MAX_ATTEMPTS,
    REFUND_RETRY_MINUTES,
)
from logger import get_logger
from services.print_worker import calc_proportional_refund, expected_counter_delta, refund_job
from services.state import _partner_friendly_status, live_state
from snmp_monitor import PrinterSnapshot, find_printer_by_serial, read_serial

logger = get_logger(__name__)
_blocked_since: Optional[float] = None
_blocked_title = ""
_last_search = 0.0
_last_heartbeat = 0.0
_public_failures = 0
_serial_checked_ip = ""


def refund_due(job: Dict[str, object]) -> float:
    """O valor da tentativa anterior ou, se não houver, o proporcional ao contador."""
    if job.get("refund_amount") is not None:
        return round(float(job["refund_amount"]), 2)
    delta = int(job.get("actual_delta") or 0)
    if delta <= 0:
        return round(float(job["amount"]), 2)
    expected = (
        expected_counter_delta(job, db.get_settings())
        if job.get("selected_pages")
        else max(1, int(job.get("total_billable_pages") or 1))
    )
    return calc_proportional_refund(float(job["amount"]), expected, delta)


def retry_failed_refunds() -> int:
    """Repete estornos que falharam, com espera crescente, por cerca de 3 dias."""
    done = 0
    for job in db.get_jobs_by_status("REFUND_ERROR"):
        now = datetime.now()
        updated = datetime.strptime(job["updated_at"], "%Y-%m-%d %H:%M:%S")
        attempts = max(1, int(job.get("refund_attempts") or 0))
        if attempts >= REFUND_RETRY_MAX_ATTEMPTS:
            continue
        wait = REFUND_RETRY_MINUTES[min(attempts, len(REFUND_RETRY_MINUTES)) - 1]
        if (now - updated).total_seconds() < wait * 60:
            continue
        amount = refund_due(job)
        # Trava atômica: o botão do painel pode ser clicado no mesmo instante
        if amount > 0 and db.update_job_if_status(job["id"], "REFUND_ERROR", status="REFUNDING"):
            live_state["beat_reconcile"] = time.monotonic()  # banco lento não é servidor travado
            done += refund_job(job, amount, "AUTO_RETRY", f"[Nova tentativa R$ {amount:.2f}]").success
    return done


def watch_blocked_printer(snap: PrinterSnapshot, maintenance: bool) -> None:
    """Papel, tampa, atolamento: avisa a loja em linguagem simples e confirma quando resolver."""
    global _blocked_since, _blocked_title
    now = time.monotonic()
    # "Imprimindo/ocupada" não é problema; offline tem alerta próprio
    if maintenance or not snap.online or snap.can_accept_job or snap.status in ("printing", "warmup"):
        if _blocked_title and snap.online and snap.can_accept_job:
            alerts.send_alert(
                "printer_ready", "✅ Impressora pronta", "O totem voltou a atender.", force=True, to_store=True
            )
            _blocked_title = ""
        if snap.can_accept_job or not snap.online:
            _blocked_since = None
        return
    if _blocked_since is None:
        _blocked_since = now
        return
    if now - _blocked_since < BLOCKED_ALERT_AFTER_S:
        return
    status = _partner_friendly_status("ONLINE", False, snap)
    sent = alerts.send_alert(
        f"blocked_{status['title']}",
        f"⚠️ {status['title']}",
        f"{status['detail']} O totem está sem vender até resolver.",
        cooldown_seconds=3600,
        to_store=True,
    )
    if sent:
        _blocked_title = status["title"]


def remember_serial(snap: PrinterSnapshot, settings: Dict[str, str]) -> None:
    global _serial_checked_ip
    ip = settings.get("printer_ip", "").strip()
    if not snap.online:
        _serial_checked_ip = ""  # pode voltar outra impressora no mesmo IP
        return
    if ip == _serial_checked_ip:
        return
    serial = read_serial(ip, settings.get("snmp_community", "public") or "public")
    if serial:
        _serial_checked_ip = ip
        old = settings.get("printer_serial")
        if serial != old:
            changed = {"printer_serial": serial}
            if old:
                # Outra impressora, outro contador: a diferença não são folhas impressas
                changed["last_audited_counter"] = ""
            db.update_settings(changed)


def search_moved_printer(settings: Dict[str, str]) -> bool:
    """O roteador do cliente trocou o IP da impressora: acha pelo nº de série e corrige."""
    global _last_search
    now = time.monotonic()
    serial, old_ip = settings.get("printer_serial", ""), settings.get("printer_ip", "").strip()
    if not serial or (_last_search and now - _last_search < PRINTER_SEARCH_INTERVAL_S):
        return False
    _last_search = now
    new_ip = find_printer_by_serial(serial, old_ip, settings.get("snmp_community", "public") or "public")
    if not new_ip or new_ip == old_ip:
        return False
    db.update_settings({"printer_ip": new_ip})
    logger.warning("Impressora mudou de IP: %s -> %s", old_ip, new_ip)
    alerts.send_alert(
        "printer_moved",
        "🔁 Impressora mudou de IP e foi reencontrada",
        f"{old_ip} → {new_ip}. Reserve um IP fixo no roteador para evitar a interrupção.",
        force=True,
    )
    return True


def send_heartbeat() -> None:
    """Sinal de vida para um monitor externo e teste do endereço público do QR Code."""
    global _last_heartbeat
    now = time.monotonic()
    if _last_heartbeat and now - _last_heartbeat < HEARTBEAT_INTERVAL_S:
        return
    _last_heartbeat = now
    settings = db.get_settings()
    threading.Thread(target=_heartbeat, args=(settings,), daemon=True).start()


def _heartbeat(settings: Dict[str, str]) -> None:
    global _public_failures
    url = settings.get("heartbeat_url", "").strip()
    if url:
        try:
            requests.get(url, timeout=10)
        except requests.RequestException:
            logger.warning("Monitor externo não respondeu")
    base = settings.get("public_base_url", "").strip().rstrip("/")
    if not base:
        return
    try:
        ok = requests.get(f"{base}/health", timeout=15).status_code == 200
    except requests.RequestException:
        ok = False
    _public_failures = 0 if ok else _public_failures + 1
    if _public_failures == 3:
        alerts.send_alert(
            "public_url_down",
            "🌐 O endereço do QR Code não está abrindo",
            f"{base} falhou 3 vezes seguidas. Verifique o túnel (Tailscale/Cloudflare) no computador do totem.",
            cooldown_seconds=6 * 3600,
        )
