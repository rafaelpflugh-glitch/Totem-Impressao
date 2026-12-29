import socket
import time
from datetime import datetime
from typing import Any, Dict, Optional

import alerts
import database as db
import security
from config import DAILY_SUMMARY_HOUR, LOW_SUPPLY_THRESHOLD_PCT, PRINTER_OFFLINE_ALERT_S
from logger import get_logger
from services.autonomy import remember_serial, search_moved_printer, send_heartbeat, watch_blocked_printer
from services.maintenance import _cleanup_expired_files, maybe_daily_backup, maybe_resume_after_breaker
from services.print_worker import print_lock
from services.retained import resolve_retained, retained_jobs
from services.state import is_maintenance_active, live_state
from snmp_monitor import PrinterSnapshot, read_printer_snapshot

logger = get_logger(__name__)
_last_keep_awake: float = 0.0
_printer_offline_since: Optional[float] = None


def _refresh_snapshot() -> PrinterSnapshot:
    s = db.get_settings()
    snap = read_printer_snapshot(
        ip=s.get("printer_ip", "").strip(),
        community=s.get("snmp_community", "public").strip() or "public",
    )
    live_state["snapshot"] = snap
    return snap


def _send_preventive_supply_alerts(snap: PrinterSnapshot, threshold: int = LOW_SUPPLY_THRESHOLD_PCT) -> None:
    """Dispara alerta preventivo no Telegram (cooldown 24h por suprimento) se < 15%."""
    for name, pct in (snap.supplies or {}).items():
        if pct is None or pct >= threshold:
            continue
        low_name = name.lower()
        is_imaging = any(tok in low_name for tok in ("imagem", "unid", "drum", "kit", "fusor", "cilindro"))
        slug = "".join(c if c.isalnum() else "_" for c in low_name).strip("_")[:32] or "item"
        title = (
            "🟠 Unidade de imagem / kit próximo do fim"
            if is_imaging
            else "🟡 Toner abaixo de 15%"
        )
        alerts.send_alert(
            f"preventive_supply_{slug}",
            title,
            f"{name}: {pct}% restante. Programe a reposição antes de parar o totem.",
            cooldown_seconds=86400,
        )


def build_daily_summary_text(machine_name: str, report: Dict[str, Any]) -> str:
    """Monta texto limpo do resumo diário para envio às 19h no Telegram."""
    s = report["summary"]
    label = report.get("period_label", "Hoje")
    gross = f"R$ {float(s.get('gross_revenue', 0.0)):.2f}".replace(".", ",")
    share = f"R$ {float(s.get('partner_share', 0.0)):.2f}".replace(".", ",")
    share_pct = s.get("revenue_share_pct", 0)
    errors_total = int(s.get("refund_error_count", 0)) + int(s.get("pending_audit_count", 0))
    return (
        f"Ponto: {machine_name}\n"
        f"Data: {label}\n"
        f"Páginas (impressas + digitalizadas): {s.get('billed_pages', 0)} ({s.get('completed_jobs', 0)} pedidos)\n"
        f"Faturamento bruto: {gross}\n"
        f"Repasse da loja ({share_pct}%): {share}\n"
        f"Estornos: {s.get('refunded_jobs', 0)} | Erros/Auditoria: {errors_total}"
    )


def maybe_send_daily_summary(now: Optional[datetime] = None) -> bool:
    """Envia resumo diário automático às 19h (horário local), no máximo 1x por dia."""
    cur = now or datetime.now()
    if cur.hour < DAILY_SUMMARY_HOUR:
        return False
    today_key = cur.strftime("%Y-%m-%d")
    s = db.get_settings()
    if s.get("last_daily_summary_date", "").strip() == today_key:
        return False
    report = db.get_financial_report(period="today")
    body = build_daily_summary_text(s.get("machine_name", "PrintFácil"), report)
    sent = alerts.send_alert(
        f"daily_summary_{today_key}",
        "📊 Resumo Diário do Totem (19h)",
        body,
        cooldown_seconds=86400,
        force=True,
    )
    if sent:
        logger.info("Resumo diário (%s) enviado ao Telegram.", today_key)
        db.update_settings({"last_daily_summary_date": today_key})
    return sent


def _maybe_send_keep_awake(settings: Dict[str, str]) -> None:
    global _last_keep_awake
    if settings.get("keep_awake_enabled") != "1":
        return
    hour = datetime.now().hour
    if not (8 <= hour <= 23):
        return
    now = time.monotonic()
    if now - _last_keep_awake < 3000:
        return
    ip = settings.get("printer_ip", "").strip()
    if not ip:
        return
    try:
        uel = b"\x1b%-12345X"
        cmd = uel + b'@PJL\r\n@PJL RDYMSG DISPLAY="ESCANEIE O QR CODE"\r\n' + uel
        with socket.create_connection((ip, 9100), timeout=4.0) as sock:
            sock.sendall(cmd)
        _last_keep_awake = now
    except OSError:
        pass


_last_presence_code = ""


def _show_presence_code(settings: Dict[str, str]) -> None:
    """Mostra no visor da impressora o código que o cliente digita para usar o scanner."""
    global _last_presence_code
    if settings.get("require_scan_presence_code") != "1":
        _last_presence_code = ""
        return
    code, _ = security.current_presence_code(settings.get("presence_secret", ""))
    if code == _last_presence_code:
        return
    uel = b"\x1b%-12345X"
    cmd = uel + f'@PJL\r\n@PJL RDYMSG DISPLAY="CODIGO DO SCANNER: {code}"\r\n'.encode("ascii") + uel
    try:
        with socket.create_connection((settings.get("printer_ip", "").strip(), 9100), timeout=4.0) as sock:
            sock.sendall(cmd)
        _last_presence_code = code
    except OSError as exc:
        logger.warning("Não foi possível exibir o código do scanner: %s", exc)


def snmp_watchdog_loop() -> None:
    global _printer_offline_since
    last_error = ""
    while True:
        try:
            live_state["beat_watchdog"] = time.monotonic()
            send_heartbeat()
            _cleanup_expired_files()
            maybe_daily_backup()

            if not print_lock.locked():
                snap = _refresh_snapshot()
                s = db.get_settings()
                remember_serial(snap, s)
                held = resolve_retained(snap)
                maybe_resume_after_breaker(
                    not held and snap.can_accept_job and snap.status == "idle", snap.life_count
                )
                watch_blocked_printer(snap, is_maintenance_active(s))
                if not held and snap.can_accept_job and snap.status == "idle" and not print_lock.locked():
                    # Com código ativo, o próprio aviso já mantém a impressora acordada
                    if s.get("require_scan_presence_code") == "1":
                        _show_presence_code(s)
                    else:
                        _maybe_send_keep_awake(s)

                # Alerta se a impressora ficar offline por mais de 3 minutos
                if not snap.online:
                    if _printer_offline_since is None:
                        _printer_offline_since = time.monotonic()
                    elif time.monotonic() - _printer_offline_since >= PRINTER_OFFLINE_ALERT_S:
                        logger.warning("Impressora offline há > %ss ip=%s", int(PRINTER_OFFLINE_ALERT_S), s.get("printer_ip"))
                        if search_moved_printer(s):
                            continue
                        alerts.send_alert(
                            "printer_offline",
                            "🔴 Impressora offline há mais de 3 min",
                            "Confira se ela está ligada na tomada e com o cabo de rede encaixado.",
                            cooldown_seconds=3600,
                            to_store=True,
                        )
                else:
                    _printer_offline_since = None
                    _send_preventive_supply_alerts(snap, threshold=LOW_SUPPLY_THRESHOLD_PCT)

                maybe_send_daily_summary()

                if (
                    not is_maintenance_active(s)
                    and snap.online
                    and snap.life_count is not None
                    and snap.status == "idle"
                    and not retained_jobs()  # folhas do pedido parado não são desvio
                    and not print_lock.locked()  # pedido começou durante a leitura SNMP
                ):
                    prev_str = db.get_setting("last_audited_counter", "").strip()
                    if not prev_str:
                        db.update_settings({"last_audited_counter": snap.life_count})
                    else:
                        prev_c = int(prev_str)
                        if snap.life_count > prev_c:
                            delta_dev = snap.life_count - prev_c
                            db.log_counter_deviation(
                                machine_id=s["machine_id"],
                                prev_counter=prev_c,
                                new_counter=snap.life_count,
                                note="Contador subiu fora de job pago e fora do modo manutenção",
                            )
                            db.update_settings({"last_audited_counter": snap.life_count})
                            logger.warning(
                                "Desvio de contador detectado: +%d pág. (%s -> %s)",
                                delta_dev, prev_c, snap.life_count,
                            )
                            alerts.send_alert(
                                "counter_deviation",
                                f"⚠️ Desvio de contador (+{delta_dev} pág.)",
                                f"Contador subiu de {prev_c} para {snap.life_count} fora de job pago/manutenção.",
                                cooldown_seconds=1800,
                            )
                        elif snap.life_count < prev_c:
                            db.update_settings({"last_audited_counter": snap.life_count})
            last_error = ""
        except Exception as exc:
            # Registra uma vez por erro distinto para não inundar o log a cada 3 s
            if repr(exc) != last_error:
                last_error = repr(exc)
                logger.exception("Erro no watchdog SNMP")
        time.sleep(3.0)
