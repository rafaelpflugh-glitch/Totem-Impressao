import io
import socket
import sys
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import qrcode
from fastapi import HTTPException, Request
from PIL import Image, ImageDraw, ImageFont

import alerts
import database as db
import security
from config import BASE_DIR, LOW_SUPPLY_THRESHOLD_PCT, PORT, TEMP_DIR
from logger import get_logger
from snmp_monitor import PrinterSnapshot
from tunnel_manager import QuickTunnelManager

logger = get_logger(__name__)

TMP_DIR = TEMP_DIR
TMP_DIR.mkdir(parents=True, exist_ok=True)

scan_lock = threading.Lock()
_last_pix_check: Dict[str, float] = {}

live_state: Dict[str, Any] = {
    "snapshot": PrinterSnapshot(online=False, block_reason="Iniciando leitura SNMP..."),
    "printing_busy": False,
    "tunnel_url": None,
}
tunnel_mgr: Optional[QuickTunnelManager] = None


def resolve_runtime(attr: str, default: Any) -> Any:
    """Resolve símbolo possivelmente patcheado em app.py (compatibilidade com testes)."""
    app_mod = sys.modules.get("app")
    if app_mod is not None and hasattr(app_mod, attr):
        return getattr(app_mod, attr)
    return default


def get_tmp_dir() -> Path:
    return resolve_runtime("TMP_DIR", TMP_DIR)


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


def is_maintenance_active(settings: Dict[str, str]) -> bool:
    return (
        settings.get("maintenance_mode", "0") == "1"
        or settings.get("machine_mode", "ONLINE") == "MAINTENANCE"
    )


def public_block_reason(snap: PrinterSnapshot) -> str:
    """Motivo da indisponibilidade em linguagem de cliente, sem flags nem dados da rede."""
    flags = set(snap.error_flags or [])
    reason = (snap.block_reason or "").lower()
    if not snap.online:
        return "Impressora sem conexão no momento. Tente novamente em alguns minutos."
    if flags & {"noPaper", "inputTrayEmpty", "inputTrayMissing"} or "sem papel" in reason:
        return "Impressora sem papel. Avise o responsável pelo local."
    if "doorOpen" in flags:
        return "A tampa da impressora está aberta. Feche a tampa para continuar."
    if "jammed" in flags:
        return "Há papel enroscado na impressora. Avise o responsável pelo local."
    if "outputFull" in flags:
        return "A bandeja de saída está cheia. Retire as folhas para continuar."
    if flags & {"noToner", "markerSupplyMissing"}:
        return "Impressora sem toner. O suporte precisa fazer a troca."
    if snap.status in ("printing", "warmup") or "ocupada" in reason:
        return "Impressora ocupada. Tente novamente em alguns segundos."
    return "Impressora em verificação técnica. Tente novamente em alguns minutos."


def _build_low_supply_alerts(snap: PrinterSnapshot, threshold: int = LOW_SUPPLY_THRESHOLD_PCT) -> List[str]:
    alerts_list: List[str] = []
    for name, pct in (snap.supplies or {}).items():
        if pct is not None and pct < threshold:
            alerts_list.append(f"{name} em {pct}%")
    return alerts_list


def require_admin(x_admin_pin: Optional[str], request: Optional[Request] = None) -> None:
    ip = security.get_client_ip(request) if request else "local"
    security.pin_guard.assert_not_locked("admin", ip)
    expected = db.get_setting("admin_pin", "1234")
    if not security.pins_match(x_admin_pin, expected):
        locked = security.pin_guard.record_failure("admin", ip)
        if locked:
            logger.warning("Bloqueio anti-força-bruta (/admin) ip=%s", ip)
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
        security.pins_match(x_partner_pin, partner_pin)
        or security.pins_match(x_partner_pin, admin_pin)
    )
    if not ok:
        locked = security.pin_guard.record_failure("partner", ip)
        if locked:
            logger.warning("Bloqueio anti-força-bruta (/parceiro) ip=%s", ip)
            alerts.send_alert(
                f"pin_bruteforce_partner_{ip}",
                "🚨 Bloqueio anti-força-bruta (/parceiro)",
                f"IP {ip} errou o PIN da loja 5 vezes e foi bloqueado por 15 minutos.",
                cooldown_seconds=900,
            )
        raise HTTPException(status_code=401, detail="PIN da loja inválido")
    security.pin_guard.record_success("partner", ip)


@lru_cache(maxsize=8)
def _render_pwa_icon_png(size: int = 512, maskable: bool = False) -> bytes:
    """Gera ícone PNG nítido em memória para instalação PWA (Android/iOS)."""
    img = Image.new("RGBA", (size, size), (9, 11, 16, 255))
    draw = ImageDraw.Draw(img)

    for y in range(size):
        t = y / max(1, size - 1)
        r = int(22 * (1 - t) + 12 * t)
        g = int(78 * (1 - t) + 150 * t)
        b = int(216 * (1 - t) + 115 * t)
        draw.line([(0, y), (size, y)], fill=(r, g, b, 255))

    if not maskable:
        mask = Image.new("L", (size, size), 0)
        mdraw = ImageDraw.Draw(mask)
        radius = int(size * 0.22)
        mdraw.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
        bg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        bg.paste(img, (0, 0), mask)
        img = bg
        draw = ImageDraw.Draw(img)

    pad = int(size * (0.24 if maskable else 0.18))
    w_box = size - 2 * pad
    lw = max(4, int(size * 0.045))

    top_x0 = pad + int(w_box * 0.20)
    top_x1 = pad + int(w_box * 0.80)
    top_y0 = pad + int(w_box * 0.04)
    top_y1 = pad + int(w_box * 0.36)
    draw.rounded_rectangle([top_x0, top_y0, top_x1, top_y1], radius=int(size * 0.03), fill=(255, 255, 255, 235))

    body_x0 = pad + int(w_box * 0.05)
    body_x1 = pad + int(w_box * 0.95)
    body_y0 = pad + int(w_box * 0.30)
    body_y1 = pad + int(w_box * 0.72)
    draw.rounded_rectangle([body_x0, body_y0, body_x1, body_y1], radius=int(size * 0.07), fill=(255, 255, 255, 255))

    led_r = max(4, int(size * 0.035))
    led_cx = body_x1 - int(w_box * 0.14)
    led_cy = body_y0 + int(w_box * 0.14)
    draw.ellipse([led_cx - led_r, led_cy - led_r, led_cx + led_r, led_cy + led_r], fill=(16, 185, 129, 255))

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


def _load_font(size: int) -> Any:
    for name in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            pass
    return ImageFont.load_default()
