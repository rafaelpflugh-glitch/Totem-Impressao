import csv
import hmac
import io
import math
import socket
import tempfile
import threading
import time
import uuid
import webbrowser
from dataclasses import asdict
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import qrcode
import uvicorn
from fastapi import FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel

import alerts
import database as db
import pdf_tools
import scanner_io
import security
from pix_gateway import get_pix_gateway, refund_with_retry
from printer_io import print_pdf_and_audit
from snmp_monitor import PrinterSnapshot, read_printer_snapshot
from tunnel_manager import QuickTunnelManager
import ui
from ui import (
    ADMIN_HTML,
    CLIENT_HTML,
    CLIENT_MANIFEST_JSON,
    MANIFEST_JSON,
    PARTNER_HTML,
    PARTNER_MANIFEST_JSON,
    SERVICE_WORKER_JS,
)

BASE_DIR = Path(__file__).parent
PORT = 8080
TMP_DIR = Path(tempfile.gettempdir()) / "totem_print_jobs"
TMP_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Totem Print MVP - Técnico & Parceiro")
if (BASE_DIR / "static").is_dir():
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
print_lock = threading.Lock()
scan_lock = threading.Lock()
pix_create_lock = threading.Lock()
_last_pix_check: Dict[str, float] = {}
_last_keep_awake: float = 0.0
_last_cleanup: float = 0.0
_printer_offline_since: Optional[float] = None

live_state: Dict[str, Any] = {
    "snapshot": PrinterSnapshot(online=False, block_reason="Iniciando leitura SNMP..."),
    "printing_busy": False,
    "tunnel_url": None,
}
tunnel_mgr: Optional[QuickTunnelManager] = None


def get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def get_effective_base_url(settings: Dict[str, str]) -> str:
    manual = (settings.get("public_base_url") or "").strip().rstrip("/")
    if manual:
        return manual
    if live_state.get("tunnel_url"):
        return str(live_state["tunnel_url"]).rstrip("/")
    return f"http://{get_lan_ip()}:{PORT}"


def build_qr_svg(url: str, px: int = 190) -> str:
    qr = qrcode.QRCode(border=2, box_size=6)
    qr.add_data(url)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    size = len(matrix)
    rects = []
    for r, row in enumerate(matrix):
        for c, val in enumerate(row):
            if val:
                rects.append(f'<rect x="{c}" y="{r}" width="1" height="1" fill="#000"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        f'width="{px}" height="{px}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#fff"/>{"".join(rects)}</svg>'
    )


def calc_price(total_pages: int, job_type: str = "PDF", color_mode: str = "bw") -> float:
    if total_pages <= 0:
        return 0.0
    s = db.get_settings()
    if job_type == "SCAN_PDF":
        ps = float(s.get("price_scan_page", "0.50") or 0.50)
        return round(total_pages * ps, 2)
    if (color_mode or "bw").lower() == "color" and s.get("printer_supports_color") == "1":
        p1 = float(s.get("price_color_first_page", "3.50") or 3.50)
        p2 = float(s.get("price_color_extra_page", "2.00") or 2.00)
    else:
        p1 = float(s.get("price_first_page", "1.50") or 1.50)
        p2 = float(s.get("price_extra_page", "0.75") or 0.75)
    return round(p1 + max(0, total_pages - 1) * p2, 2)


def calc_proportional_refund(total_amount: float, expected_total: int, actual_delta: int) -> float:
    """Estorna estritamente as páginas que não saíram na impressora."""
    if total_amount <= 0 or expected_total <= 0:
        return 0.0
    printed = max(0, min(int(expected_total), int(actual_delta or 0)))
    unprinted = max(0, int(expected_total) - printed)
    if unprinted == 0:
        return 0.0
    if printed == 0:
        return round(float(total_amount), 2)
    return round(float(total_amount) * (unprinted / float(expected_total)), 2)


@lru_cache(maxsize=8)
def _render_pwa_icon_png(size: int = 512, maskable: bool = False) -> bytes:
    """Gera ícone PNG nítido em memória para instalação PWA (Android/iOS)."""
    img = Image.new("RGBA", (size, size), (9, 11, 16, 255))
    draw = ImageDraw.Draw(img)

    # Gradiente vertical sutil azul -> esmeralda
    for y in range(size):
        t = y / max(1, size - 1)
        r = int(22 * (1 - t) + 12 * t)
        g = int(78 * (1 - t) + 150 * t)
        b = int(216 * (1 - t) + 115 * t)
        draw.line([(0, y), (size, y)], fill=(r, g, b, 255))

    if not maskable:
        # Borda arredondada para ícone padrão
        mask = Image.new("L", (size, size), 0)
        mdraw = ImageDraw.Draw(mask)
        radius = int(size * 0.22)
        mdraw.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
        bg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        bg.paste(img, (0, 0), mask)
        img = bg
        draw = ImageDraw.Draw(img)

    # Ícone de impressora minimalista centralizado (respeitando safe zone para maskable)
    pad = int(size * (0.24 if maskable else 0.18))
    w_box = size - 2 * pad
    lw = max(4, int(size * 0.045))

    # Papel superior
    top_x0 = pad + int(w_box * 0.20)
    top_x1 = pad + int(w_box * 0.80)
    top_y0 = pad + int(w_box * 0.04)
    top_y1 = pad + int(w_box * 0.36)
    draw.rounded_rectangle([top_x0, top_y0, top_x1, top_y1], radius=int(size * 0.03), fill=(255, 255, 255, 235))

    # Corpo da impressora
    body_x0 = pad + int(w_box * 0.05)
    body_x1 = pad + int(w_box * 0.95)
    body_y0 = pad + int(w_box * 0.30)
    body_y1 = pad + int(w_box * 0.72)
    draw.rounded_rectangle([body_x0, body_y0, body_x1, body_y1], radius=int(size * 0.07), fill=(255, 255, 255, 255))

    # LED verde no canto direito do corpo
    led_r = max(4, int(size * 0.035))
    led_cx = body_x1 - int(w_box * 0.14)
    led_cy = body_y0 + int(w_box * 0.14)
    draw.ellipse([led_cx - led_r, led_cy - led_r, led_cx + led_r, led_cy + led_r], fill=(16, 185, 129, 255))

    # Folha saindo embaixo com 2 linhas coloridas (representando P&B + Cor)
    out_x0 = pad + int(w_box * 0.22)
    out_x1 = pad + int(w_box * 0.78)
    out_y0 = pad + int(w_box * 0.56)
    out_y1 = pad + int(w_box * 0.96)
    draw.rounded_rectangle(
        [out_x0, out_y0, out_x1, out_y1],
        radius=int(size * 0.03),
        fill=(243, 246, 252, 255),
        outline=(15, 23, 42, 255),
        width=max(2, lw // 2),
    )
    line_x0 = out_x0 + int(w_box * 0.09)
    line_x1 = out_x1 - int(w_box * 0.09)
    l1_y = out_y0 + int(w_box * 0.14)
    l2_y = out_y0 + int(w_box * 0.26)
    draw.line([(line_x0, l1_y), (line_x1, l1_y)], fill=(37, 99, 235, 255), width=max(3, lw // 2))
    draw.line([(line_x0, l2_y), (line_x1 - int(w_box * 0.12), l2_y)], fill=(16, 185, 129, 255), width=max(3, lw // 2))

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def cleanup_job_files(job_id: str) -> None:
    for suffix in ("_orig.pdf", "_print.pdf"):
        p = TMP_DIR / f"{job_id}{suffix}"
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
    ttl_seconds = max(900, (exp_mins + 5) * 60)
    for f in TMP_DIR.glob("*.pdf"):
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


def require_admin(x_admin_pin: Optional[str], request: Optional[Request] = None) -> None:
    ip = security.get_client_ip(request) if request else "local"
    security.pin_guard.assert_not_locked("admin", ip)
    expected = db.get_setting("admin_pin", "1234")
    if not x_admin_pin or not hmac.compare_digest(x_admin_pin, expected):
        locked = security.pin_guard.record_failure("admin", ip)
        if locked:
            alerts.send_alert(
                f"pin_bruteforce_admin_{ip}",
                "🚨 Bloqueio anti-força-bruta (/admin)",
                f"IP {ip} errou o PIN técnico 5 vezes e foi bloqueado por 15 minutos.",
                cooldown_seconds=900,
            )
        raise HTTPException(status_code=401, detail="PIN técnico inválido")
    security.pin_guard.record_success("admin", ip)


def require_partner(x_partner_pin: Optional[str], request: Optional[Request] = None) -> None:
    ip = security.get_client_ip(request) if request else "local"
    security.pin_guard.assert_not_locked("partner", ip)
    partner_pin = db.get_setting("partner_pin", "0000")
    admin_pin = db.get_setting("admin_pin", "1234")
    ok = bool(
        x_partner_pin
        and (
            hmac.compare_digest(x_partner_pin, partner_pin)
            or hmac.compare_digest(x_partner_pin, admin_pin)
        )
    )
    if not ok:
        locked = security.pin_guard.record_failure("partner", ip)
        if locked:
            alerts.send_alert(
                f"pin_bruteforce_partner_{ip}",
                "🚨 Bloqueio anti-força-bruta (/parceiro)",
                f"IP {ip} errou o PIN da loja 5 vezes e foi bloqueado por 15 minutos.",
                cooldown_seconds=900,
            )
        raise HTTPException(status_code=401, detail="PIN da loja inválido")
    security.pin_guard.record_success("partner", ip)


def _refresh_snapshot() -> PrinterSnapshot:
    s = db.get_settings()
    snap = read_printer_snapshot(
        ip=s.get("printer_ip", "").strip(),
        community=s.get("snmp_community", "public").strip() or "public",
    )
    live_state["snapshot"] = snap
    return snap


def _load_font(size: int) -> Any:
    for name in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            pass
    return ImageFont.load_default()


def generate_test_page_pdf(
    dst_path: Path, settings: Dict[str, str], snap: PrinterSnapshot
) -> None:
    """Gera uma página A4 de diagnóstico técnico com escala de cinza, barras CMYK/RGB e telemetria."""
    w, h = 1240, 1754
    is_color = settings.get("printer_supports_color") == "1" or snap.is_color
    img = Image.new("RGB" if is_color else "L", (w, h), (255, 255, 255) if is_color else 255)
    draw = ImageDraw.Draw(img)
    ink = (15, 23, 42) if is_color else 0
    muted_ink = (80, 90, 110) if is_color else 60

    f_title = _load_font(42)
    f_sub = _load_font(26)
    f_body = _load_font(23)

    draw.rectangle([70, 70, w - 70, h - 70], outline=ink, width=4)
    title_txt = (
        "TOTEM PRINT - TESTE TECNICO (COLORIDO)"
        if is_color
        else "TOTEM PRINT - PAGINA DE TESTE TECNICO"
    )
    draw.text((110, 110), title_txt, fill=ink, font=f_title)
    draw.line([(110, 175), (w - 110, 175)], fill=ink, width=3)

    lines = [
        f"Data / Hora      : {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}",
        f"Ponto / Maquina  : {settings.get('machine_name', '')} ({settings.get('machine_id', '')})",
        f"IP / Protocolo   : {settings.get('printer_ip', '')} ({settings.get('print_protocol', 'ipp').upper()})",
        f"Modo de Cor      : {'COLORIDO (RGB/CMYK)' if is_color else 'MONOCROMATICO (P&B)'}",
        f"Equipamento      : {(snap.model or 'N/A')[:68]}",
        f"Contador Inicial : {snap.life_count if snap.life_count is not None else 'N/A'}",
        f"Gateway Pix      : {settings.get('pix_mode', 'MOCK')}",
        "",
        "SUPRIMENTOS (SNMP):",
    ]
    if snap.supplies:
        for k, v in snap.supplies.items():
            if v is not None:
                lines.append(f"  - {k}: {v}%")
    else:
        lines.append("  - Nenhum suprimento lido")

    y = 210
    for line in lines:
        draw.text((110, y), line, fill=ink, font=f_body)
        y += 38

    if is_color:
        y += 28
        draw.text((110, y), "TESTE DE CORES (CMYK / RGB):", fill=ink, font=f_sub)
        y += 45
        swatches = [
            ("CIANO", (0, 174, 239)),
            ("MAGENTA", (236, 0, 140)),
            ("AMARELO", (255, 242, 0)),
            ("PRETO", (0, 0, 0)),
            ("VERMELHO", (220, 38, 38)),
            ("VERDE", (16, 185, 129)),
            ("AZUL", (37, 99, 235)),
        ]
        sw_w = (w - 220) // len(swatches)
        for idx, (label, rgb) in enumerate(swatches):
            x0 = 110 + idx * sw_w
            draw.rectangle([x0, y, x0 + sw_w - 10, y + 120], fill=rgb, outline=ink, width=2)
            draw.text((x0 + 6, y + 130), label, fill=ink, font=_load_font(18))
        y += 185

    # Escala de contraste (0% a 100% preto) para checar fusor / tambor
    y += 25
    draw.text((110, y), "TESTE DE DENSIDADE / CONTRASTE DO TONER:", fill=ink, font=f_sub)
    y += 48
    bar_w = (w - 220) // 10
    for i in range(10):
        v = int(255 - (i + 1) * 25.5)
        shade = (v, v, v) if is_color else v
        x0 = 110 + i * bar_w
        draw.rectangle([x0, y, x0 + bar_w - 8, y + 120], fill=shade, outline=ink, width=2)
        draw.text((x0 + 14, y + 132), f"{(i + 1) * 10}%", fill=ink, font=f_body)

    # Linhas de alinhamento de margem
    y += 210
    draw.line([(110, y), (w - 110, y)], fill=ink, width=2)
    draw.text(
        (110, y + 25),
        "Impressao contabilizada automaticamente como PAGINA_TESTE (sem cobranca).",
        fill=muted_ink,
        font=f_body,
    )

    img.save(str(dst_path), "PDF", resolution=150.0)


def is_maintenance_active(settings: Dict[str, str]) -> bool:
    return (
        settings.get("maintenance_mode", "0") == "1"
        or settings.get("machine_mode", "ONLINE") == "MAINTENANCE"
    )


def _build_low_supply_alerts(snap: PrinterSnapshot, threshold: int = 15) -> List[str]:
    alerts_list: List[str] = []
    for name, pct in (snap.supplies or {}).items():
        if pct is not None and pct < threshold:
            alerts_list.append(f"{name} em {pct}%")
    return alerts_list


def _send_preventive_supply_alerts(snap: PrinterSnapshot, threshold: int = 15) -> None:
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
    if cur.hour < 19:
        return False
    today_key = cur.strftime("%Y-%m-%d")
    s = db.get_settings()
    if s.get("last_daily_summary_date", "").strip() == today_key:
        return False
    report = db.get_financial_report(period="today")
    body = build_daily_summary_text(s.get("machine_name", "Totem Print"), report)
    sent = alerts.send_alert(
        f"daily_summary_{today_key}",
        "📊 Resumo Diário do Totem (19h)",
        body,
        cooldown_seconds=86400,
        force=True,
    )
    if sent:
        db.update_settings({"last_daily_summary_date": today_key})
    return sent


def _partner_friendly_status(
    machine_mode: str, printing_busy: bool, snap: PrinterSnapshot
) -> Dict[str, str]:
    """Traduz flags técnicas SNMP para avisos claros para o pessoal da loja."""
    if machine_mode == "MAINTENANCE":
        return {
            "level": "warn",
            "title": "Em manutenção técnica",
            "detail": "O totem está pausado pelo suporte técnico e volta em breve.",
        }
    if printing_busy:
        return {
            "level": "ok",
            "title": "Imprimindo pedido agora",
            "detail": "Um cliente acabou de pagar via Pix e o documento está saindo.",
        }
    if not snap.online:
        return {
            "level": "err",
            "title": "Impressora sem conexão",
            "detail": "Verifique se a máquina está ligada na tomada e com o cabo de rede conectado.",
        }

    flags = set(snap.error_flags or [])
    if flags & {"noPaper", "inputTrayEmpty", "inputTrayMissing"} or "sem papel" in snap.block_reason.lower():
        return {
            "level": "warn",
            "title": "Repor papel A4 na bandeja",
            "detail": "A bandeja está aberta ou vazia. Basta abastecer com sulfite A4 e fechar.",
        }
    if "doorOpen" in flags:
        return {
            "level": "warn",
            "title": "Tampa da impressora aberta",
            "detail": "Feche firmemente a tampa frontal/traseira para o totem voltar a atender.",
        }
    if "jammed" in flags:
        return {
            "level": "err",
            "title": "Papel enroscado",
            "detail": "Retire a folha presa com cuidado ou avise o suporte técnico.",
        }
    if flags & {"noToner", "markerSupplyMissing"}:
        return {
            "level": "err",
            "title": "Toner / Suprimento no fim",
            "detail": "Avise o técnico para realizar a troca do cartucho.",
        }
    if not snap.can_accept_job:
        return {
            "level": "err",
            "title": "Atenção técnica necessária",
            "detail": "A máquina pausou automaticamente por segurança. Avise o técnico.",
        }

    low = _build_low_supply_alerts(snap)
    if low:
        return {
            "level": "ok",
            "title": "Operando normalmente (Suprimento baixo em breve)",
            "detail": "O totem está atendendo normalmente. O técnico já foi avisado para repor insumo.",
        }

    return {
        "level": "ok",
        "title": "Totem operando normalmente",
        "detail": "Pronto para receber impressões, xerox e digitalizações via Pix.",
    }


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


def snmp_watchdog_loop() -> None:
    global _printer_offline_since
    while True:
        try:
            _cleanup_expired_files()
            s_exp = db.get_settings()
            exp_mins = int(s_exp.get("pix_expire_minutes", "10") or 10)
            for expired_id in db.expire_stale_awaiting_jobs(exp_mins):
                cleanup_job_files(expired_id)

            if not print_lock.locked():
                snap = _refresh_snapshot()
                s = db.get_settings()
                _maybe_send_keep_awake(s)

                # Alerta se a impressora ficar offline por mais de 3 minutos
                if not snap.online:
                    if _printer_offline_since is None:
                        _printer_offline_since = time.monotonic()
                    elif time.monotonic() - _printer_offline_since >= 180.0:
                        alerts.send_alert(
                            "printer_offline",
                            "🔴 Impressora offline há mais de 3 min",
                            f"IP {s.get('printer_ip')} sem resposta SNMP ({snap.block_reason}).",
                            cooldown_seconds=1800,
                        )
                else:
                    _printer_offline_since = None
                    _send_preventive_supply_alerts(snap, threshold=15)

                maybe_send_daily_summary()

                if (
                    not is_maintenance_active(s)
                    and snap.online
                    and snap.life_count is not None
                    and snap.status == "idle"
                ):
                    prev_str = s.get("last_audited_counter", "").strip()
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
                            alerts.send_alert(
                                "counter_deviation",
                                f"⚠️ Desvio de contador (+{delta_dev} pág.)",
                                f"Contador subiu de {prev_c} para {snap.life_count} fora de job pago/manutenção.",
                                cooldown_seconds=1800,
                            )
                        elif snap.life_count < prev_c:
                            db.update_settings({"last_audited_counter": snap.life_count})
        except Exception:
            pass
        time.sleep(3.0)


@app.on_event("startup")
def on_startup() -> None:
    global tunnel_mgr
    db.init_db()
    db.recover_stuck_jobs()
    threading.Thread(target=snmp_watchdog_loop, daemon=True).start()

    if not db.get_setting("public_base_url", "").strip():
        tunnel_mgr = QuickTunnelManager(
            local_port=PORT,
            on_url=lambda u: live_state.__setitem__("tunnel_url", u),
        )
        tunnel_mgr.start()


@app.on_event("shutdown")
def on_shutdown() -> None:
    if tunnel_mgr:
        tunnel_mgr.stop()


# --- Páginas HTML e PWA ---
@app.get("/", response_class=HTMLResponse)
@app.get("/p/{machine_id}", response_class=HTMLResponse)
def client_page(machine_id: str = "") -> str:
    return ui.render_client_html()


@app.get("/admin", response_class=HTMLResponse)
def admin_page() -> str:
    return ui.render_admin_html()


@app.get("/parceiro", response_class=HTMLResponse)
def partner_page() -> str:
    return ui.render_partner_html()


@app.get("/manifest.json")
def manifest() -> JSONResponse:
    return JSONResponse(MANIFEST_JSON, media_type="application/manifest+json")


@app.get("/manifest-parceiro.json")
def partner_manifest() -> JSONResponse:
    return JSONResponse(PARTNER_MANIFEST_JSON, media_type="application/manifest+json")


@app.get("/manifest-cliente.json")
def client_manifest(machine_id: str = Query(default="")) -> JSONResponse:
    s = db.get_settings()
    data = dict(CLIENT_MANIFEST_JSON)
    m_name = (s.get("machine_name") or "Totem Print").strip()
    data["name"] = f"{m_name} — Impressão Expressa"
    data["short_name"] = m_name[:12] if len(m_name) <= 12 else "Totem Print"
    if machine_id:
        data["start_url"] = f"/p/{machine_id}"
    return JSONResponse(data, media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker() -> Response:
    return Response(
        content=SERVICE_WORKER_JS,
        media_type="application/javascript; charset=utf-8",
        headers={
            "Service-Worker-Allowed": "/",
            "Cache-Control": "no-cache, no-store, must-revalidate",
        },
    )


@app.get("/icon-192.png")
def icon_192() -> Response:
    return Response(
        content=_render_pwa_icon_png(192, False),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/icon-512.png")
def icon_512() -> Response:
    return Response(
        content=_render_pwa_icon_png(512, False),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/icon-maskable-512.png")
def icon_maskable_512() -> Response:
    return Response(
        content=_render_pwa_icon_png(512, True),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/apple-touch-icon.png")
def apple_touch_icon() -> Response:
    return Response(
        content=_render_pwa_icon_png(180, False),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.post("/share-target")
async def pwa_share_target(
    request: Request,
    file: Optional[UploadFile] = File(default=None),
) -> RedirectResponse:
    """Recebe PDF ou foto compartilhada direto do WhatsApp/Galeria para o PWA instalado."""
    if is_maintenance_active(db.get_settings()):
        return RedirectResponse(url="/", status_code=303)
    try:
        security.rate_limiter.check_or_raise("share", security.get_client_ip(request), 10, 300.0)
    except HTTPException:
        return RedirectResponse(url="/?share_err=rate", status_code=303)
    if not file:
        return RedirectResponse(url="/?share_err=empty", status_code=303)
    raw = await file.read()
    if not raw or len(raw) > 40 * 1024 * 1024:
        return RedirectResponse(url="/?share_err=size", status_code=303)

    job_id = uuid.uuid4().hex[:12]
    orig_pdf = TMP_DIR / f"{job_id}_orig.pdf"
    fname = (file.filename or "arquivo_compartilhado").strip()
    supports_color = db.get_setting("printer_supports_color", "0") == "1"
    default_color = "color" if supports_color else "bw"

    try:
        pdf_tools.validate_upload_filename(fname)
        if raw.lstrip().startswith(b"%PDF-") or fname.lower().endswith(".pdf"):
            orig_pdf.write_bytes(raw)
            total_pages = pdf_tools.count_pdf_pages(orig_pdf)
            job_type = "PDF"
        else:
            total_pages = pdf_tools.image_to_a4_pdf(
                raw, orig_pdf, color_mode="color" if supports_color else "gray"
            )
            job_type = "IMAGE"
    except Exception:
        cleanup_job_files(job_id)
        return RedirectResponse(url="/?share_err=invalid", status_code=303)

    job = {
        "id": job_id,
        "machine_id": db.get_setting("machine_id", "tabacaria_01"),
        "filename": fname[:80],
        "job_type": job_type,
        "orig_pages": total_pages,
        "page_range": "",
        "selected_pages": total_pages,
        "copies": 1,
        "duplex": False,
        "color_mode": default_color,
        "total_billable_pages": total_pages,
        "amount": calc_price(total_pages, job_type, default_color),
        "status": "DRAFT",
    }
    db.create_job(job)
    return RedirectResponse(url=f"/?job={job_id}&shared=1", status_code=303)


@app.get("/health")
def health_check() -> Dict[str, Any]:
    s = db.get_settings()
    return {
        "status": "ok",
        "machine_id": s.get("machine_id"),
        "printer_online": bool(live_state["snapshot"].online),
    }


# --- Fluxo do Cliente ---
@app.get("/api/public/status")
def public_status() -> Dict[str, Any]:
    s = db.get_settings()
    snap: PrinterSnapshot = live_state["snapshot"]
    maint = is_maintenance_active(s)

    if maint:
        available, reason = False, "Totem em manutenção, voltamos em instantes."
    elif live_state["printing_busy"] or print_lock.locked():
        available, reason = False, "Outra impressão está saindo agora. Aguarde alguns segundos e atualize."
    elif not snap.can_accept_job:
        available, reason = False, f"Impressora indisponível ({snap.block_reason})."
    else:
        available, reason = True, "Pronta"

    supports_color = s.get("printer_supports_color", "0") == "1"
    return {
        "machine_id": s["machine_id"],
        "machine_name": s["machine_name"],
        "available": available,
        "maintenance_mode": maint,
        "reason": reason,
        "supports_color": supports_color,
        "require_scan_code": s.get("require_scan_presence_code", "0") == "1",
        "allow_flatbed": s.get("allow_flatbed", "0") == "1",
        "support_whatsapp": (s.get("support_whatsapp") or "").strip(),
        "printer_model": snap.model,
        "price_first_page": float(s["price_first_page"]),
        "price_extra_page": float(s["price_extra_page"]),
        "price_color_first_page": float(s.get("price_color_first_page", "3.50")),
        "price_color_extra_page": float(s.get("price_color_extra_page", "2.00")),
        "price_scan_page": float(s.get("price_scan_page", "0.50")),
    }


@app.post("/api/jobs/upload")
async def upload_file(request: Request, file: UploadFile = File(...)) -> Dict[str, Any]:
    if is_maintenance_active(db.get_settings()):
        raise HTTPException(503, "Totem em manutenção, voltamos em instantes.")
    security.rate_limiter.check_or_raise(
        "upload",
        security.get_client_ip(request),
        max_calls=15,
        window_seconds=300.0,
        message="Muitos envios em sequência. Aguarde 1 minuto e tente novamente.",
    )
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "Arquivo vazio.")
    if len(raw) > 40 * 1024 * 1024:
        raise HTTPException(400, "Arquivo muito grande (máximo 40 MB).")

    job_id = uuid.uuid4().hex[:12]
    orig_pdf = TMP_DIR / f"{job_id}_orig.pdf"
    fname = (file.filename or "documento").strip()
    supports_color = db.get_setting("printer_supports_color", "0") == "1"
    default_color = "color" if supports_color else "bw"
    low_res_warning: Optional[str] = None

    try:
        pdf_tools.validate_upload_filename(fname)
        if raw.lstrip().startswith(b"%PDF-") or fname.lower().endswith(".pdf"):
            orig_pdf.write_bytes(raw)
            total_pages = pdf_tools.count_pdf_pages(orig_pdf)
            job_type = "PDF"
        else:
            _, _, low_res_warning = pdf_tools.inspect_image_resolution(raw)
            total_pages = pdf_tools.image_to_a4_pdf(
                raw, orig_pdf, color_mode="color" if supports_color else "gray"
            )
            job_type = "IMAGE"
    except ValueError as exc:
        cleanup_job_files(job_id)
        raise HTTPException(400, str(exc))
    except Exception as exc:
        cleanup_job_files(job_id)
        raise HTTPException(400, f"Não foi possível processar o arquivo: {exc}")

    job = {
        "id": job_id,
        "machine_id": db.get_setting("machine_id", "tabacaria_01"),
        "filename": fname[:80],
        "job_type": job_type,
        "orig_pages": total_pages,
        "page_range": "",
        "selected_pages": total_pages,
        "copies": 1,
        "duplex": False,
        "color_mode": default_color,
        "total_billable_pages": total_pages,
        "amount": calc_price(total_pages, job_type, default_color),
        "status": "DRAFT",
    }
    db.create_job(job)
    out = db.get_job(job_id)  # type: ignore
    out["low_res"] = bool(low_res_warning)
    if low_res_warning:
        out["low_res_warning"] = low_res_warning
    return out


@app.post("/api/jobs/upload-id")
async def upload_id(
    request: Request,
    front: UploadFile = File(...),
    back: UploadFile = File(...),
) -> Dict[str, Any]:
    if is_maintenance_active(db.get_settings()):
        raise HTTPException(503, "Totem em manutenção, voltamos em instantes.")
    security.rate_limiter.check_or_raise(
        "upload",
        security.get_client_ip(request),
        max_calls=15,
        window_seconds=300.0,
        message="Muitos envios em sequência. Aguarde 1 minuto e tente novamente.",
    )
    b1 = await front.read()
    b2 = await back.read()
    if not b1 or not b2:
        raise HTTPException(400, "Envie as duas fotos (frente e verso).")
    if len(b1) > 20 * 1024 * 1024 or len(b2) > 20 * 1024 * 1024:
        raise HTTPException(400, "Cada foto deve ter no máximo 20 MB.")

    job_id = uuid.uuid4().hex[:12]
    orig_pdf = TMP_DIR / f"{job_id}_orig.pdf"
    supports_color = db.get_setting("printer_supports_color", "0") == "1"
    default_color = "color" if supports_color else "bw"
    low_res_warning: Optional[str] = None
    try:
        _, _, w1 = pdf_tools.inspect_image_resolution(b1)
        _, _, w2 = pdf_tools.inspect_image_resolution(b2)
        low_res_warning = w1 or w2
        pdf_tools.id_front_back_to_a4_pdf(
            b1, b2, orig_pdf, color_mode="color" if supports_color else "gray"
        )
    except Exception as exc:
        cleanup_job_files(job_id)
        raise HTTPException(400, f"Erro ao montar frente e verso: {exc}")

    job = {
        "id": job_id,
        "machine_id": db.get_setting("machine_id", "tabacaria_01"),
        "filename": "Documento Frente e Verso (A4).pdf",
        "job_type": "ID_CARD",
        "orig_pages": 1,
        "page_range": "1",
        "selected_pages": 1,
        "copies": 1,
        "duplex": False,
        "color_mode": default_color,
        "total_billable_pages": 1,
        "amount": calc_price(1, "ID_CARD", default_color),
        "status": "DRAFT",
    }
    db.create_job(job)
    out = db.get_job(job_id)  # type: ignore
    out["low_res"] = bool(low_res_warning)
    if low_res_warning:
        out["low_res_warning"] = low_res_warning
    return out


class ScanReq(BaseModel):
    mode: str = "XEROX"
    source: str = "Feeder"
    color: str = "Grayscale8"
    adf_duplex: bool = False
    job_id: Optional[str] = None
    presence_code: str = ""


@app.post("/api/jobs/scan")
def scan_document(req: ScanReq, request: Request) -> Dict[str, Any]:
    security.rate_limiter.check_or_raise(
        "scan",
        security.get_client_ip(request),
        max_calls=10,
        window_seconds=300.0,
        message="Muitos acionamentos do scanner em sequência. Aguarde alguns instantes.",
    )
    s = db.get_settings()
    if is_maintenance_active(s):
        raise HTTPException(503, "Totem em manutenção, voltamos em instantes.")

    allow_flatbed = s.get("allow_flatbed", "0") == "1"
    req_source_norm = (req.source or "").strip().lower()
    if not allow_flatbed and req_source_norm in ("platen", "vidro", "flatbed"):
        raise HTTPException(
            400,
            "Digitalização pelo vidro está desabilitada neste totem. Use o alimentador superior (ADF).",
        )

    if s.get("require_scan_presence_code", "0") == "1" and not req.job_id:
        secret = s.get("presence_secret", "")
        if not security.verify_presence_code(secret, req.presence_code):
            raise HTTPException(
                403,
                "Código de presença inválido. Digite o código de 4 dígitos exibido na tela do totem.",
            )

    if not scan_lock.acquire(blocking=False):
        raise HTTPException(503, "Scanner em uso por outro cliente. Aguarde alguns segundos.")

    try:
        job_type = "SCAN_PDF" if req.mode.upper() == "SCAN_PDF" else "XEROX"
        supports_color = s.get("printer_supports_color", "0") == "1"
        allow_color_scan = (job_type == "SCAN_PDF") or supports_color
        color = "RGB24" if (allow_color_scan and req.color == "RGB24") else "Grayscale8"
        job_color_mode = "color" if (supports_color and color == "RGB24" and job_type == "XEROX") else "bw"
        source = "Feeder" if (not allow_flatbed or req_source_norm == "feeder") else "Platen"

        try:
            jpegs = scanner_io.scan_from_escl(
                ip=s["printer_ip"].strip(),
                source=source,
                color_mode=color,
                dpi=300,
                adf_duplex=bool(req.adf_duplex) and source == "Feeder",
            )
        except scanner_io.ScanError as exc:
            if exc.alert_admin:
                alerts.send_alert(
                    f"scanner_{exc.code}",
                    f"⚠️ Falha física no ADF ({exc.code})",
                    str(exc),
                    cooldown_seconds=900,
                )
            raise HTTPException(exc.status_code, str(exc))
        except Exception as exc:
            raise HTTPException(502, str(exc))

        if req.job_id:
            existing = db.get_job(req.job_id)
            if not existing or existing["status"] != "DRAFT":
                raise HTTPException(404, "Sessão de scanner expirada. Recomece.")
            orig_pdf = TMP_DIR / f"{existing['id']}_orig.pdf"
            ex_color = existing.get("color_mode", "bw")
            total_pages = scanner_io.images_to_pdf_append(
                jpegs,
                dst_pdf=orig_pdf,
                existing_pdf=orig_pdf,
                enhance_bw=(existing["job_type"] == "XEROX" and ex_color != "color"),
                dpi=300.0,
            )
            db.update_job(
                existing["id"],
                orig_pages=total_pages,
                selected_pages=total_pages,
                total_billable_pages=total_pages,
                amount=calc_price(total_pages, existing["job_type"], ex_color),
            )
            return db.get_job(existing["id"])  # type: ignore

        job_id = uuid.uuid4().hex[:12]
        orig_pdf = TMP_DIR / f"{job_id}_orig.pdf"
        try:
            total_pages = scanner_io.images_to_pdf_append(
                jpegs,
                dst_pdf=orig_pdf,
                enhance_bw=(job_type == "XEROX" and job_color_mode != "color"),
                dpi=300.0,
            )
            fname = "Digitalização PDF" if job_type == "SCAN_PDF" else "Xerox Multifuncional"
            job = {
                "id": job_id,
                "machine_id": s["machine_id"],
                "filename": f"{fname} ({'ADF' if source == 'Feeder' else 'Vidro'})",
                "job_type": job_type,
                "orig_pages": total_pages,
                "page_range": "",
                "selected_pages": total_pages,
                "copies": 1,
                "duplex": False,
                "color_mode": job_color_mode,
                "total_billable_pages": total_pages,
                "amount": calc_price(total_pages, job_type, job_color_mode),
                "status": "DRAFT",
                "download_token": security.new_download_token() if job_type == "SCAN_PDF" else "",
            }
            db.create_job(job)
        except Exception:
            cleanup_job_files(job_id)
            raise
        return db.get_job(job_id)  # type: ignore
    finally:
        scan_lock.release()


class ConfigureReq(BaseModel):
    page_range: str = ""
    copies: int = 1
    duplex: bool = False
    color_mode: Optional[str] = None


@app.post("/api/jobs/{job_id}/configure")
def configure_job(job_id: str, req: ConfigureReq) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job or job["status"] != "DRAFT":
        raise HTTPException(404, "Pedido não encontrado ou já finalizado.")

    copies = 1 if job["job_type"] == "SCAN_PDF" else max(1, min(50, int(req.copies)))
    try:
        indices = pdf_tools.parse_page_range(req.page_range, int(job["orig_pages"]))
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    selected_pages = len(indices)
    total_billable = selected_pages * copies
    duplex = (job["job_type"] != "SCAN_PDF") and bool(req.duplex) and selected_pages > 1

    supports_color = db.get_setting("printer_supports_color", "0") == "1"
    requested_color = (req.color_mode or job.get("color_mode") or "bw").lower()
    color_mode = "color" if (supports_color and requested_color == "color" and job["job_type"] != "SCAN_PDF") else "bw"

    db.update_job(
        job_id,
        page_range=req.page_range.strip(),
        selected_pages=selected_pages,
        copies=copies,
        duplex=1 if duplex else 0,
        color_mode=color_mode,
        total_billable_pages=total_billable,
        amount=calc_price(total_billable, job["job_type"], color_mode),
    )
    return db.get_job(job_id)  # type: ignore


@app.post("/api/jobs/{job_id}/pix")
def create_pix_for_job(job_id: str, request: Request) -> Dict[str, Any]:
    security.rate_limiter.check_or_raise(
        "pix",
        security.get_client_ip(request),
        max_calls=12,
        window_seconds=300.0,
        message="Muitas cobranças Pix geradas em sequência. Aguarde 1 minuto.",
    )
    with pix_create_lock:
        job = db.get_job(job_id)
        if not job:
            raise HTTPException(404, "Pedido não encontrado.")

        s = db.get_settings()
        # Idempotência: se o Pix já foi gerado para este pedido, reaproveita sem duplicar cobrança
        if job["status"] == "AWAITING_PAYMENT" and job.get("pix_code"):
            out = dict(job)
            out["pix_mode"] = s.get("pix_mode", "MOCK").upper()
            out["pix_qr_svg"] = build_qr_svg(job["pix_code"], px=180)
            return out

        if job["status"] != "DRAFT":
            raise HTTPException(409, f"Este pedido não pode gerar Pix (status atual: {job['status']}).")

        if is_maintenance_active(s):
            raise HTTPException(503, "Totem em manutenção, voltamos em instantes.")

        if job["job_type"] != "SCAN_PDF":
            if live_state["printing_busy"] or print_lock.locked():
                raise HTTPException(503, "Máquina imprimindo outro pedido. Tente em alguns segundos.")
            snap = _refresh_snapshot()
            if not snap.can_accept_job:
                raise HTTPException(503, f"Impressora bloqueada antes do Pix: {snap.block_reason}")

        orig_pdf = TMP_DIR / f"{job_id}_orig.pdf"
        print_pdf = TMP_DIR / f"{job_id}_print.pdf"
        if not orig_pdf.exists():
            raise HTTPException(410, "Arquivo expirado. Faça o envio novamente.")

        try:
            indices = pdf_tools.parse_page_range(job["page_range"], int(job["orig_pages"]))
            pdf_tools.slice_pdf(orig_pdf, print_pdf, indices)
        except Exception as exc:
            print_pdf.unlink(missing_ok=True)
            raise HTTPException(400, f"Erro ao preparar páginas: {exc}")

        base_url = get_effective_base_url(s)
        webhook_url = f"{base_url}/api/webhooks/mercadopago" if base_url.startswith("https://") else None

        try:
            gw = get_pix_gateway(s)
            charge = gw.create_charge(
                job_id=job_id,
                amount=float(job["amount"]),
                description=f"{job['job_type']} {job['total_billable_pages']} pag - {s['machine_name']}",
                webhook_url=webhook_url,
            )
        except Exception as exc:
            print_pdf.unlink(missing_ok=True)
            raise HTTPException(502, str(exc))

        db.update_job(
            job_id,
            status="AWAITING_PAYMENT",
            pix_txid=charge.txid,
            pix_code=charge.copia_e_cola,
        )
        # Só apaga o original após gerar o Pix com sucesso (permite retry se gateway oscilar)
        orig_pdf.unlink(missing_ok=True)
        out = db.get_job(job_id)  # type: ignore
        out["pix_mode"] = charge.mode
        out["pix_qr_svg"] = build_qr_svg(charge.copia_e_cola, px=180)
        return out


def _handle_late_expired_payment(job: Dict[str, Any], e2e_id: str = "") -> None:
    """Se um pagamento Pix chegar após o pedido expirar, estorna automaticamente uma única vez."""
    job_id = job["id"]
    if not db.claim_late_payment_refund(job_id, "Pix recebido após expiração — iniciando estorno.", e2e_id=e2e_id):
        return

    def _refund_worker() -> None:
        s = db.get_settings()
        gw = get_pix_gateway(s)
        res = refund_with_retry(
            gw,
            txid=job.get("pix_txid") or job_id,
            e2e_id=e2e_id or job.get("pix_e2e_id") or "",
            amount=float(job["amount"]),
            reason="LATE_PAYMENT_REFUND",
        )
        db.update_job(
            job_id,
            status="REFUNDED" if res.success else "REFUND_ERROR",
            message=f"Pix pago após expiração | {res.message}",
        )
        alerts.send_alert(
            f"late_refund_{job_id}",
            "⏱️ Pix pago após expiração (estornado)" if res.success else "🚨 Falha ao estornar Pix expirado",
            f"Pedido #{job_id} — R$ {float(job['amount']):.2f} — {res.message}",
            force=True,
        )

    threading.Thread(target=_refund_worker, daemon=True).start()


def _trigger_print_if_unclaimed(job_id: str, reason_msg: str, e2e_id: str = "") -> None:
    if db.claim_job_paid(job_id, reason_msg, e2e_id=e2e_id):
        threading.Thread(target=_execute_print_job, args=(job_id,), daemon=True).start()
        return
    job = db.get_job(job_id)
    if job and job["status"] == "EXPIRED":
        _handle_late_expired_payment(job, e2e_id=e2e_id)


def _execute_print_job(job_id: str) -> None:
    job = db.get_job(job_id)
    if not job:
        return

    if job["job_type"] == "SCAN_PDF":
        pdf_file = TMP_DIR / f"{job_id}_print.pdf"
        if pdf_file.exists():
            db.update_job(
                job_id,
                status="COMPLETED",
                message="Digitalização concluída! PDF liberado para download.",
            )
        else:
            s = db.get_settings()
            gw = get_pix_gateway(s)
            refund = refund_with_retry(
                gw,
                txid=job.get("pix_txid") or job_id,
                e2e_id=job.get("pix_e2e_id") or "",
                amount=float(job["amount"]),
                reason="MISSING_SCAN_PDF",
            )
            db.update_job(
                job_id,
                status="REFUNDED" if refund.success else "REFUND_ERROR",
                message=f"PDF digitalizado expirou antes do pagamento | {refund.message}",
            )
        return

    with print_lock:
        live_state["printing_busy"] = True
        try:
            s = db.get_settings()
            print_pdf = TMP_DIR / f"{job_id}_print.pdf"
            if not print_pdf.exists():
                gw = get_pix_gateway(s)
                refund = refund_with_retry(
                    gw,
                    txid=job.get("pix_txid") or job_id,
                    e2e_id=job.get("pix_e2e_id") or "",
                    amount=float(job["amount"]),
                    reason="MISSING_FILE",
                )
                db.update_job(
                    job_id,
                    status="REFUNDED" if refund.success else "REFUND_ERROR",
                    message=f"Arquivo ausente antes da impressão | {refund.message}",
                )
                return

            db.update_job(job_id, status="PRINTING", message="Enviando para a impressora...")

            selected_pages = int(job["selected_pages"])
            copies = int(job["copies"])
            duplex = bool(job["duplex"])
            if duplex and s.get("duplex_counter_mode") == "per_sheet":
                expected_per_copy = math.ceil(selected_pages / 2)
            else:
                expected_per_copy = selected_pages

            last_progress_msg = ""

            def _on_progress(msg: str) -> None:
                nonlocal last_progress_msg
                if msg and msg != last_progress_msg:
                    last_progress_msg = msg
                    db.update_job(job_id, message=msg)

            def _on_recoverable_alert(flags: set) -> None:
                if flags & {"noPaper", "inputTrayEmpty", "outputFull"}:
                    alerts.send_alert(
                        f"midjob_recover_{job_id}",
                        "📄 Atenção física durante impressão",
                        f"Pedido #{job_id} ({job['filename']}) pausado por: {', '.join(sorted(flags))}. "
                        "Aguardando até 90s para reposição/fechamento.",
                        force=True,
                    )

            res = print_pdf_and_audit(
                ip=s["printer_ip"].strip(),
                pdf_path=str(print_pdf),
                expected_pages=expected_per_copy,
                copies=copies,
                duplex=duplex,
                color_mode=job.get("color_mode", "bw"),
                job_id=job_id,
                community=s.get("snmp_community", "public").strip() or "public",
                protocol=s.get("print_protocol", "ipp"),
                duplex_counter_mode=s.get("duplex_counter_mode", "per_face"),
                on_progress=_on_progress,
                on_recoverable_alert=_on_recoverable_alert,
            )

            if res.count_after is not None:
                db.update_settings({"last_audited_counter": res.count_after})

            if res.status == "SUCCESS":
                db.update_job(
                    job_id,
                    status="COMPLETED",
                    count_before=res.count_before,
                    count_after=res.count_after,
                    actual_delta=res.actual_delta,
                    message=res.message,
                )
            elif res.status == "PENDING_AUDIT":
                db.update_job(
                    job_id,
                    status="PENDING_AUDIT",
                    count_before=res.count_before,
                    count_after=res.count_after,
                    actual_delta=res.actual_delta,
                    message=res.message,
                )
                alerts.send_alert(
                    f"pending_audit_{job_id}",
                    "🚨 PENDING_AUDIT (possível cabo desconectado)",
                    f"Pedido #{job_id} ({job['filename']}) — R$ {float(job['amount']):.2f} | {res.message}",
                    force=True,
                )
            else:
                expected_total = max(1, expected_per_copy * copies)
                refund_amt = calc_proportional_refund(
                    float(job["amount"]), expected_total, res.actual_delta
                )
                if refund_amt <= 0:
                    db.update_job(
                        job_id,
                        status="COMPLETED",
                        count_before=res.count_before,
                        count_after=res.count_after,
                        actual_delta=res.actual_delta,
                        message=f"{res.message} (todas as folhas ja contabilizadas)",
                    )
                else:
                    gw = get_pix_gateway(s)
                    refund = refund_with_retry(
                        gw,
                        txid=job.get("pix_txid") or job_id,
                        e2e_id=job.get("pix_e2e_id") or "",
                        amount=refund_amt,
                        reason=res.status,
                    )
                    partial_note = (
                        f" [Estorno proporcional: R$ {refund_amt:.2f}]"
                        if refund_amt < float(job["amount"])
                        else ""
                    )
                    db.update_job(
                        job_id,
                        status="REFUNDED" if refund.success else "REFUND_ERROR",
                        count_before=res.count_before,
                        count_after=res.count_after,
                        actual_delta=res.actual_delta,
                        message=f"{res.message}{partial_note} | {refund.message}",
                    )
                    if not refund.success:
                        alerts.send_alert(
                            f"refund_error_{job_id}",
                            "🚨 REFUND_ERROR (estorno Pix falhou)",
                            f"Pedido #{job_id} — R$ {refund_amt:.2f} | {refund.message}",
                            force=True,
                        )
                    elif "retido na fila" in (res.message or "").lower():
                        alerts.send_alert(
                            f"retained_queue_{job_id}",
                            "⚠️ Possível job retido na memória da impressora",
                            f"Pedido #{job_id} estornado (R$ {refund_amt:.2f}) após timeout físico. "
                            "Confira/cancele eventual trabalho retido ao repor papel ou fechar tampa.",
                            force=True,
                        )
        finally:
            cleanup_job_files(job_id)
            live_state["printing_busy"] = False
            _refresh_snapshot()


@app.get("/api/jobs/{job_id}/download")
def download_scanned_pdf(
    job_id: str,
    token: str = Query(default=""),
) -> FileResponse:
    job = db.get_job(job_id)
    if not job or job["job_type"] != "SCAN_PDF" or job["status"] != "COMPLETED":
        raise HTTPException(403, "PDF não liberado para download.")
    expected_tok = (job.get("download_token") or "").strip()
    if expected_tok and not security.verify_download_token(expected_tok, token):
        raise HTTPException(403, "Token de download inválido ou ausente.")
    pdf_file = TMP_DIR / f"{job_id}_print.pdf"
    if not pdf_file.exists():
        raise HTTPException(410, "PDF expirado por segurança (LGPD).")
    return FileResponse(
        path=str(pdf_file),
        media_type="application/pdf",
        filename=f"digitalizacao_{job_id}.pdf",
    )


@app.post("/api/jobs/{job_id}/pay-mock")
def pay_mock(job_id: str) -> Dict[str, Any]:
    s = db.get_settings()
    if s.get("pix_mode", "MOCK").upper() != "MOCK":
        raise HTTPException(403, "Simulação bloqueada: gateway em modo real.")
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "Pedido não encontrado.")
    _trigger_print_if_unclaimed(job_id, "Pagamento Pix simulado confirmado.")
    return db.get_job(job_id)  # type: ignore


@app.post("/api/webhooks/mercadopago")
async def mercadopago_webhook(request: Request) -> Dict[str, str]:
    txid = request.query_params.get("data.id") or request.query_params.get("id")
    if not txid:
        try:
            body = await request.json()
            txid = str(body.get("data", {}).get("id") or body.get("id") or "")
        except Exception:
            txid = ""

    if txid:
        job = db.get_job_by_txid(txid)
        if job and job["status"] in ("AWAITING_PAYMENT", "EXPIRED"):
            s = db.get_settings()
            if s.get("pix_mode", "").upper() == "MERCADO_PAGO":
                try:
                    st = get_pix_gateway(s).check_status(txid)
                    if st.state == "approved":
                        _trigger_print_if_unclaimed(job["id"], "Pix aprovado (Webhook MP).", e2e_id=st.e2e_id)
                except Exception:
                    pass
    return {"status": "ok"}


@app.post("/api/webhooks/inter")
async def inter_webhook(request: Request) -> Dict[str, str]:
    try:
        body = await request.json()
        for item in body.get("pix", []):
            txid = str(item.get("txid", ""))
            e2e = str(item.get("endToEndId", ""))
            if not txid:
                continue
            job = db.get_job_by_txid(txid)
            if job and job["status"] in ("AWAITING_PAYMENT", "EXPIRED"):
                s = db.get_settings()
                if s.get("pix_mode", "").upper() == "INTER_PJ":
                    st = get_pix_gateway(s).check_status(txid)
                    if st.state == "approved":
                        _trigger_print_if_unclaimed(
                            job["id"], "Pix aprovado (Webhook Inter PJ).", e2e_id=st.e2e_id or e2e
                        )
    except Exception:
        pass
    return {"status": "ok"}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "Pedido não encontrado.")

    if job["status"] == "AWAITING_PAYMENT" and job.get("pix_txid"):
        s = db.get_settings()
        mode = s.get("pix_mode", "MOCK").upper()
        if mode in ("MERCADO_PAGO", "INTER_PJ"):
            now = time.monotonic()
            if now - _last_pix_check.get(job_id, 0.0) >= 2.5:
                _last_pix_check[job_id] = now
                try:
                    st = get_pix_gateway(s).check_status(job["pix_txid"])
                    if st.state == "approved":
                        _trigger_print_if_unclaimed(
                            job_id, f"Pix aprovado ({mode}).", e2e_id=st.e2e_id
                        )
                        job = db.get_job(job_id)  # type: ignore
                except Exception:
                    pass
    if job["status"] == "AWAITING_PAYMENT":
        s_now = db.get_settings()
        job["pix_mode"] = s_now.get("pix_mode", "MOCK").upper()
        if job.get("pix_code"):
            job["pix_qr_svg"] = build_qr_svg(job["pix_code"], px=180)
    return job


# --- Rotas Admin (Técnico) ---
class PinLoginReq(BaseModel):
    pin: str


@app.post("/api/admin/login")
def admin_login(req: PinLoginReq, request: Request) -> Dict[str, bool]:
    require_admin(req.pin.strip(), request=request)
    return {"ok": True}


@app.get("/api/admin/settings")
def admin_get_settings(
    request: Request,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, str]:
    require_admin(x_admin_pin, request=request)
    return db.get_settings()


@app.post("/api/admin/settings")
def admin_save_settings(
    payload: Dict[str, Any],
    request: Request,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(x_admin_pin, request=request)
    allowed = {
        "machine_name",
        "machine_id",
        "printer_ip",
        "snmp_community",
        "printer_supports_color",
        "price_first_page",
        "price_extra_page",
        "price_color_first_page",
        "price_color_extra_page",
        "price_scan_page",
        "revenue_share_pct",
        "admin_pin",
        "partner_pin",
        "pix_mode",
        "mp_access_token",
        "mp_payer_email",
        "inter_client_id",
        "inter_client_secret",
        "inter_pix_key",
        "inter_cert_path",
        "inter_key_path",
        "keep_awake_enabled",
        "print_protocol",
        "duplex_counter_mode",
        "public_base_url",
        "require_scan_presence_code",
        "allow_flatbed",
        "maintenance_mode",
        "support_whatsapp",
        "pix_expire_minutes",
        "telegram_bot_token",
        "telegram_chat_id",
    }
    clean = {k: v for k, v in payload.items() if k in allowed}
    # Sanitiza campos numéricos para impedir crash em float()/int() caso salvem vazio/inválido
    numeric_bounds = {
        "price_first_page": (0.01, 500.0, 2),
        "price_extra_page": (0.0, 500.0, 2),
        "price_color_first_page": (0.01, 500.0, 2),
        "price_color_extra_page": (0.0, 500.0, 2),
        "price_scan_page": (0.01, 500.0, 2),
        "revenue_share_pct": (0.0, 100.0, 1),
        "pix_expire_minutes": (2.0, 60.0, 0),
    }
    for k, (lo, hi, dec) in numeric_bounds.items():
        if k in clean:
            try:
                val = float(str(clean[k]).replace(",", ".").strip())
            except ValueError:
                raise HTTPException(400, f"Valor numérico inválido para '{k}'.")
            val = max(lo, min(hi, val))
            clean[k] = str(int(round(val))) if dec == 0 else f"{val:.{dec}f}"

    if "maintenance_mode" in clean:
        m_on = str(clean["maintenance_mode"]).strip().lower() in ("1", "true", "yes", "on")
        clean["maintenance_mode"] = "1" if m_on else "0"
        clean["machine_mode"] = "MAINTENANCE" if m_on else "ONLINE"
        if not m_on:
            active_m = db.get_active_maintenance()
            if active_m:
                db.finish_maintenance(int(active_m["id"]), live_state["snapshot"].life_count)
    db.update_settings(clean)
    _refresh_snapshot()
    return {"ok": True}


@app.post("/api/admin/test-telegram")
def admin_test_telegram(
    request: Request,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(x_admin_pin, request=request)
    ok, msg = alerts.send_alert_sync(
        "✅ Teste de Alerta Telegram",
        "Conexão de alertas operacionais do Totem Print validada com sucesso!",
    )
    return {"ok": ok, "message": msg}


class ProbePrinterReq(BaseModel):
    ip: str
    community: str = "public"


@app.post("/api/admin/probe-printer")
def admin_probe_printer(
    req: ProbePrinterReq,
    request: Request,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """Consulta SNMP imediata em qualquer IP para testar conexão e detectar se a impressora é colorida."""
    require_admin(x_admin_pin, request=request)
    ip = req.ip.strip()
    if not ip:
        raise HTTPException(400, "Informe o IP da impressora.")
    snap = read_printer_snapshot(ip=ip, community=req.community.strip() or "public")
    return asdict(snap)


@app.post("/api/admin/test-page")
def admin_print_test_page(
    request: Request,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """Dispara 1 página de diagnóstico A4 contabilizada como manutenção técnica."""
    require_admin(x_admin_pin, request=request)
    if not print_lock.acquire(blocking=False):
        raise HTTPException(409, "Impressora ocupada no momento. Aguarde concluir o pedido atual.")

    tmp_pdf = TMP_DIR / f"testpage_{uuid.uuid4().hex[:8]}.pdf"
    live_state["printing_busy"] = True
    try:
        s = db.get_settings()
        snap = _refresh_snapshot()
        generate_test_page_pdf(tmp_pdf, s, snap)
        test_color = "color" if (s.get("printer_supports_color") == "1" or snap.is_color) else "bw"
        res = print_pdf_and_audit(
            ip=s["printer_ip"].strip(),
            pdf_path=str(tmp_pdf),
            expected_pages=1,
            copies=1,
            duplex=False,
            color_mode=test_color,
            job_id="TESTPAGE",
            community=s.get("snmp_community", "public").strip() or "public",
            protocol=s.get("print_protocol", "ipp"),
        )
        if res.count_after is not None:
            db.log_instant_maintenance(
                machine_id=s["machine_id"],
                reason="PAGINA_TESTE",
                start_counter=res.count_before,
                end_counter=res.count_after,
            )
        return {
            "ok": res.status == "SUCCESS",
            "status": res.status,
            "message": res.message,
            "count_before": res.count_before,
            "count_after": res.count_after,
        }
    finally:
        tmp_pdf.unlink(missing_ok=True)
        live_state["printing_busy"] = False
        _refresh_snapshot()
        print_lock.release()


@app.get("/api/admin/export-csv")
def admin_export_csv(
    request: Request,
    period: str = Query(default="month"),
    x_admin_pin: Optional[str] = Header(default=None),
) -> Response:
    require_admin(x_admin_pin, request=request)
    rows = db.get_jobs_for_export(period=period)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(
        [
            "Data",
            "ID",
            "Tipo",
            "Arquivo",
            "Paginas_Faturadas",
            "Duplex",
            "Valor_BRL",
            "Status",
            "Contador_Antes",
            "Contador_Depois",
            "Observacao",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r["created_at"],
                r["id"],
                r["job_type"],
                r["filename"],
                r["total_billable_pages"],
                "Sim" if r["duplex"] else "Nao",
                f"{float(r['amount']):.2f}".replace(".", ","),
                r["status"],
                r["count_before"] if r["count_before"] is not None else "",
                r["count_after"] if r["count_after"] is not None else "",
                r["message"] or "",
            ]
        )

    csv_bytes = buf.getvalue().encode("utf-8-sig")
    fname = f"totem_fechamento_{period}_{datetime.now().strftime('%Y%m%d')}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.post("/api/admin/jobs/{job_id}/retry-refund")
def admin_retry_refund(
    job_id: str,
    request: Request,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(x_admin_pin, request=request)
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "Pedido não encontrado.")
    if job["status"] != "REFUND_ERROR":
        raise HTTPException(409, f"Reenvio de estorno permitido apenas para REFUND_ERROR (atual: {job['status']}).")
    s = db.get_settings()
    expected_total = max(1, int(job.get("total_billable_pages") or 1))
    actual_delta = int(job.get("actual_delta") or 0)
    refund_amt = (
        calc_proportional_refund(float(job["amount"]), expected_total, actual_delta)
        if actual_delta > 0
        else round(float(job["amount"]), 2)
    )
    if refund_amt <= 0:
        raise HTTPException(409, "Todas as páginas deste pedido já foram contabilizadas.")
    gw = get_pix_gateway(s)
    res = refund_with_retry(
        gw,
        txid=job.get("pix_txid") or job_id,
        e2e_id=job.get("pix_e2e_id") or "",
        amount=refund_amt,
        reason="ADMIN_RETRY",
    )
    if res.success:
        db.update_job(job_id, status="REFUNDED", message=f"[Reenvio R$ {refund_amt:.2f}] {res.message}")
    return {"ok": res.success, "message": res.message}


class MaintenanceReq(BaseModel):
    enable: bool
    reason: str = "MANUTENCAO"


@app.post("/api/admin/maintenance")
def admin_maintenance(
    req: MaintenanceReq,
    request: Request,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(x_admin_pin, request=request)
    snap = _refresh_snapshot()
    s = db.get_settings()
    active = db.get_active_maintenance()

    if req.enable:
        if not active:
            db.start_maintenance(s["machine_id"], req.reason, snap.life_count)
        db.update_settings({"maintenance_mode": "1"})
    else:
        if active:
            db.finish_maintenance(int(active["id"]), snap.life_count)
        else:
            db.update_settings({"machine_mode": "ONLINE"})
        db.update_settings({"maintenance_mode": "0"})

    return {"ok": True, "machine_mode": db.get_setting("machine_mode")}


@app.get("/api/admin/dashboard")
def admin_dashboard(
    request: Request,
    period: str = Query(default="month"),
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(x_admin_pin, request=request)
    s = db.get_settings()
    base = get_effective_base_url(s)
    client_url = f"{base}/p/{s['machine_id']}"
    partner_url = f"{base}/parceiro"
    snap: PrinterSnapshot = live_state["snapshot"]

    presence_code, presence_ttl = security.current_presence_code(s.get("presence_secret", ""))
    return {
        "machine_name": s["machine_name"],
        "machine_mode": "MAINTENANCE" if is_maintenance_active(s) else "ONLINE",
        "pix_mode": s.get("pix_mode", "MOCK"),
        "supports_color": s.get("printer_supports_color", "0") == "1",
        "detected_color": bool(snap.is_color),
        "require_scan_code": s.get("require_scan_presence_code", "0") == "1",
        "presence_code": presence_code,
        "presence_ttl": presence_ttl,
        "printing_busy": live_state["printing_busy"],
        "tunnel_url": live_state.get("tunnel_url"),
        "tunnel_status": tunnel_mgr.status if tunnel_mgr else "URL manual",
        "snapshot": asdict(snap),
        "low_supply_alerts": _build_low_supply_alerts(snap),
        "active_maintenance": db.get_active_maintenance(),
        "client_url": client_url,
        "partner_url": partner_url,
        "qr_svg": build_qr_svg(client_url, px=190),
        "report": db.get_financial_report(period=period),
    }


# --- Rotas Portal do Parceiro (Empresa / Tabacaria / Condomínio) ---
@app.post("/api/partner/login")
def partner_login(req: PinLoginReq, request: Request) -> Dict[str, bool]:
    require_partner(req.pin.strip(), request=request)
    return {"ok": True}


@app.get("/api/partner/dashboard")
def partner_dashboard(
    request: Request,
    period: str = Query(default="month"),
    x_partner_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_partner(x_partner_pin, request=request)
    s = db.get_settings()
    snap: PrinterSnapshot = live_state["snapshot"]
    report = db.get_financial_report(period=period)
    base = get_effective_base_url(s)
    client_url = f"{base}/p/{s['machine_id']}"

    type_labels = {
        "PDF": "Impressão PDF",
        "IMAGE": "Impressão Foto",
        "ID_CARD": "RG / CNH (2 lados)",
        "XEROX": "Xerox",
        "SCAN_PDF": "Digitalização PDF",
    }
    status_labels = {
        "COMPLETED": "Concluído",
        "REFUNDED": "Estornado",
        "PRINTING": "Imprimindo",
        "PAID": "Pago",
        "AWAITING_PAYMENT": "Aguardando Pix",
        "DRAFT": "Rascunho",
        "FAILED": "Falhou",
        "REFUND_ERROR": "Em suporte",
        "PENDING_AUDIT": "Em auditoria",
    }

    clean_jobs = []
    for j in report["recent_jobs"]:
        if j["status"] in ("DRAFT", "AWAITING_PAYMENT"):
            continue
        clean_jobs.append(
            {
                "created_at": j["created_at"],
                "service": type_labels.get(j["job_type"], j["job_type"]),
                "pages": j["total_billable_pages"],
                "amount": j["amount"],
                "status": status_labels.get(j["status"], j["status"]),
                "is_ok": j["status"] == "COMPLETED",
            }
        )

    return {
        "machine_name": s["machine_name"],
        "period": report["period"],
        "period_label": report["period_label"],
        "friendly_status": _partner_friendly_status(
            "MAINTENANCE" if is_maintenance_active(s) else "ONLINE",
            live_state["printing_busy"] or print_lock.locked(),
            snap,
        ),
        "summary": {
            "completed_jobs": report["summary"]["completed_jobs"],
            "billed_pages": report["summary"]["billed_pages"],
            "gross_revenue": report["summary"]["gross_revenue"],
            "revenue_share_pct": report["summary"]["revenue_share_pct"],
            "partner_share": report["summary"]["partner_share"],
            "refunded_jobs": report["summary"]["refunded_jobs"],
            "maintenance_pages": report["summary"]["maintenance_pages"],
        },
        "client_url": client_url,
        "qr_svg": build_qr_svg(client_url, px=160),
        "recent_jobs": clean_jobs[:25],
    }

import screen_designer
app.include_router(screen_designer.create_router(lambda: f"{get_effective_base_url(db.get_settings())}/p/{db.get_setting('machine_id', 'tabacaria_01')}"))
if __name__ == "__main__":
    url = f"http://127.0.0.1:{PORT}/admin"
    print("Totem Print MVP iniciando...")
    print(f"Painel Técnico  : {url}  (PIN inicial: 1234)")
    print(f"Portal da Loja  : http://127.0.0.1:{PORT}/parceiro  (PIN inicial: 0000)")
    threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")