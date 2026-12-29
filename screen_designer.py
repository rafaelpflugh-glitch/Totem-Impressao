import io
import json
import socket
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import qrcode
from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from PIL import Image, ImageDraw, ImageFont

import database as db
import security
import ui
from services.state import require_admin

BASE_DIR = Path(__file__).parent

DEFAULT_VISOR_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "width": 800,
    "height": 360,
    "pad_top": 0,
    "pad_bottom": 0,
    "qr_size": 270,
    "badge": "AUTOATENDIMENTO PIX",
    "line1": "Escaneie o",
    "line2": "QR Code",
    "line3": "para imprimir",
    "bullet1": "- PDF, Fotos e RG/CNH",
    "bullet2": "- Xerox e Scanner p/ PDF",
    "bullet3": "- Sem cadastro e na hora",
    "qr_hint": "Aponte a camera do celular",
    "footer": "",
    "pjl_text": "ESCANEIE O QR CODE PARA IMPRIMIR",
}


def load_visor_config() -> Dict[str, Any]:
    raw = db.get_setting("visor_config", "")
    cfg = dict(DEFAULT_VISOR_CONFIG)
    if raw:
        try:
            saved = json.loads(raw)
            if isinstance(saved, dict):
                cfg.update(saved)
        except Exception:
            pass
    if not cfg.get("footer"):
        cfg["footer"] = db.get_setting("machine_name", "PrintFácil")
    return cfg


def save_visor_config(updates: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_visor_config()
    for k in DEFAULT_VISOR_CONFIG.keys():
        if k in updates:
            default = DEFAULT_VISOR_CONFIG[k]
            if isinstance(default, bool):
                cfg[k] = bool(updates[k])
            elif isinstance(default, int):
                try:
                    cfg[k] = max(0, min(1600, int(updates[k])))
                except (TypeError, ValueError):
                    raise HTTPException(400, f"Valor inválido para '{k}'.")
            else:
                cfg[k] = str(updates[k] or "")[:120]
    db.update_settings({"visor_config": json.dumps(cfg, ensure_ascii=False)})
    return cfg


def _load_font(size: int, bold: bool = False):
    candidates = (
        ["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"]
        if bold
        else ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"]
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, max(10, int(size)))
        except Exception:
            pass
    return ImageFont.load_default()


def render_visor_image(cfg: Dict[str, Any], client_url: str, show_guides: bool = False) -> Image.Image:
    w = max(320, min(1600, int(cfg.get("width", 800) or 800)))
    h = max(200, min(1200, int(cfg.get("height", 360) or 360)))
    pad_top = max(0, min(h // 2, int(cfg.get("pad_top", 0) or 0)))
    pad_bottom = max(0, min(h // 2, int(cfg.get("pad_bottom", 0) or 0)))
    pad_x = max(16, int(w * 0.04))

    safe_top = pad_top
    safe_bottom = max(safe_top + 120, h - pad_bottom)
    safe_h = safe_bottom - safe_top
    safe_w = max(240, w - 2 * pad_x)
    scale = max(0.48, min(1.3, min(safe_h / 320.0, safe_w / 720.0)))

    img = Image.new("RGB", (w, h), (11, 16, 27))
    draw = ImageDraw.Draw(img)

    draw.rectangle([0, 0, w, 4], fill=(16, 185, 129))
    draw.rectangle([0, h - 4, w, h], fill=(37, 99, 235))

    if show_guides:
        if pad_top > 0:
            draw.rectangle([0, 0, w, pad_top], fill=(30, 41, 59))
            draw.line([(0, pad_top), (w, pad_top)], fill=(245, 158, 11), width=2)
            draw.text((12, max(4, pad_top // 2 - 8)), "Margem superior", fill=(251, 191, 36), font=_load_font(14))
        if pad_bottom > 0:
            draw.rectangle([0, h - pad_bottom, w, h], fill=(30, 41, 59))
            draw.line([(0, h - pad_bottom), (w, h - pad_bottom)], fill=(245, 158, 11), width=2)
            draw.text((12, h - pad_bottom + max(4, pad_bottom // 2 - 8)), "Margem inferior", fill=(251, 191, 36), font=_load_font(14))

    if not bool(cfg.get("enabled", True)):
        f_off = _load_font(int(34 * scale), bold=True)
        f_sub = _load_font(int(20 * scale), bold=False)
        msg1 = "Modo Totem Desabilitado"
        msg2 = "Impressora liberada para uso interno"
        b1 = draw.textbbox((0, 0), msg1, font=f_off)
        b2 = draw.textbbox((0, 0), msg2, font=f_sub)
        cy = safe_top + safe_h // 2
        draw.text(((w - (b1[2] - b1[0])) // 2, cy - 36), msg1, fill=(251, 191, 36), font=f_off)
        draw.text(((w - (b2[2] - b2[0])) // 2, cy + 12), msg2, fill=(148, 163, 184), font=f_sub)
        return img

    f_hint = _load_font(int(17 * scale), bold=True)
    qr_hint = str(cfg.get("qr_hint") or "").strip()
    hint_h = int(26 * scale) if qr_hint else 0

    req_qr = int(cfg.get("qr_size", 270) or 270)
    card_size = min(req_qr, safe_h - hint_h - 14, int(safe_w * 0.46))
    card_size = max(96, card_size)
    qr_pad = max(6, int(10 * scale))
    qr_inner = max(72, card_size - 2 * qr_pad)

    qr_x = w - pad_x - card_size
    qr_y = safe_top + (safe_h - (card_size + hint_h)) // 2

    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        border=1,
        box_size=10,
    )
    qr.add_data(client_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    qr_img = qr_img.resize((qr_inner, qr_inner), Image.Resampling.NEAREST)

    draw.rounded_rectangle(
        [qr_x, qr_y, qr_x + card_size, qr_y + card_size],
        radius=max(8, int(14 * scale)),
        fill=(255, 255, 255),
    )
    img.paste(qr_img, (qr_x + qr_pad, qr_y + qr_pad))

    if qr_hint:
        hb = draw.textbbox((0, 0), qr_hint, font=f_hint)
        hx = qr_x + (card_size - (hb[2] - hb[0])) // 2
        draw.text((hx, qr_y + card_size + int(6 * scale)), qr_hint, fill=(96, 165, 250), font=f_hint)

    f_badge = _load_font(int(14 * scale), bold=True)
    f_l1 = _load_font(int(36 * scale), bold=True)
    f_l2 = _load_font(int(40 * scale), bold=True)
    f_l3 = _load_font(int(30 * scale), bold=True)
    f_bul = _load_font(int(18 * scale), bold=False)
    f_foot = _load_font(int(16 * scale), bold=False)

    items = []
    badge = str(cfg.get("badge") or "").strip()
    if badge:
        items.append(("badge", badge, f_badge, int(30 * scale)))
    for key, font, color, gap in [
        ("line1", f_l1, (243, 246, 252), int(40 * scale)),
        ("line2", f_l2, (52, 211, 153), int(44 * scale)),
        ("line3", f_l3, (243, 246, 252), int(38 * scale)),
    ]:
        txt = str(cfg.get(key) or "").strip()
        if txt:
            items.append(("text", txt, font, gap, color))

    bullets = [str(cfg.get(k) or "").strip() for k in ("bullet1", "bullet2", "bullet3")]
    bullets = [b for b in bullets if b]
    if bullets:
        items.append(("spacer", int(8 * scale)))
        for b in bullets:
            items.append(("text", b, f_bul, int(25 * scale), (203, 213, 225)))

    footer = str(cfg.get("footer") or "").strip()
    if db.get_setting("require_scan_presence_code", "0") == "1":
        code, _ = security.current_presence_code(db.get_setting("presence_secret", ""))
        footer = f"{footer} | Cod. Scanner: {code}" if footer else f"Cod. Scanner: {code}"
    if footer:
        items.append(("spacer", int(8 * scale)))
        items.append(("text", footer[:42], f_foot, int(22 * scale), (143, 155, 179)))

    total_h = sum(it[1] if it[0] == "spacer" else it[3] for it in items)
    y = safe_top + max(0, (safe_h - total_h) // 2)
    x = pad_x

    for it in items:
        kind = it[0]
        if kind == "spacer":
            y += it[1]
        elif kind == "badge":
            _, txt, font, step = it
            bb = draw.textbbox((0, 0), txt, font=font)
            bw = (bb[2] - bb[0]) + int(24 * scale)
            bh = (bb[3] - bb[1]) + int(12 * scale)
            draw.rounded_rectangle([x, y, x + bw, y + bh], radius=bh // 2, fill=(16, 185, 129))
            draw.text((x + int(12 * scale), y + int(5 * scale)), txt, fill=(9, 11, 16), font=font)
            y += step + int(6 * scale)
        else:
            _, txt, font, step, color = it
            draw.text((x, y), txt, fill=color, font=font)
            y += step

    return img


def sync_local_files(cfg: Dict[str, Any], client_url: str) -> None:
    """Atualiza tela_mx611.jpg e tela_mx611.png na pasta do projeto sempre que salvar."""
    img = render_visor_image(cfg, client_url, show_guides=False)
    img.save(BASE_DIR / "tela_mx611.jpg", format="JPEG", quality=95)
    img.save(BASE_DIR / "tela_mx611.png", format="PNG")


def send_pjl_display_message(ip: str, message: str) -> None:
    # Sem quebras de linha: não pode virar outro comando PJL
    safe_msg = "".join(c for c in (message or "") if c.isprintable()).replace('"', "'").strip()[:40]
    uel = b"\x1b%-12345X"
    cmd = uel + f'@PJL\r\n@PJL RDYMSG DISPLAY="{safe_msg}"\r\n'.encode("latin-1", errors="ignore") + uel
    with socket.create_connection((ip, 9100), timeout=5.0) as sock:
        sock.sendall(cmd)


VISOR_HTML = ui.VISOR_HTML


def create_router(get_client_url: Callable[[], str]) -> APIRouter:
    router = APIRouter()

    def _check_pin(pin_val: Optional[str], request: Request) -> None:
        require_admin(pin_val, request=request)

    @router.get("/visor", response_class=HTMLResponse)
    def visor_page() -> str:
        return ui.render_visor_html()

    @router.get("/api/visor/config")
    def get_config(
        request: Request,
        x_admin_pin: Optional[str] = Header(default=None),
    ) -> Dict[str, Any]:
        _check_pin(x_admin_pin, request)
        return load_visor_config()

    @router.post("/api/visor/config")
    def post_config(
        payload: Dict[str, Any],
        request: Request,
        x_admin_pin: Optional[str] = Header(default=None),
    ) -> Dict[str, Any]:
        _check_pin(x_admin_pin, request)
        cfg = save_visor_config(payload)
        try:
            sync_local_files(cfg, get_client_url())
        except Exception:
            pass
        return cfg

    @router.get("/api/visor/image")
    def get_image(
        request: Request,
        fmt: str = Query(default="png"),
        guides: int = Query(default=0),
        download: int = Query(default=0),
        x_admin_pin: Optional[str] = Header(default=None),
    ) -> Response:
        _check_pin(x_admin_pin, request)
        cfg = load_visor_config()
        url = get_client_url()
        img = render_visor_image(cfg, url, show_guides=bool(guides))
        if not guides:
            try:
                sync_local_files(cfg, url)
            except Exception:
                pass
        buf = io.BytesIO()
        is_jpg = fmt.lower() in ("jpg", "jpeg")
        if is_jpg:
            img.save(buf, format="JPEG", quality=95)
            media = "image/jpeg"
            ext = "jpg"
        else:
            img.save(buf, format="PNG")
            media = "image/png"
            ext = "png"

        headers = {
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
        }
        if download:
            headers["Content-Disposition"] = f'attachment; filename="tela_visor_{cfg["width"]}x{cfg["height"]}.{ext}"'
        return Response(content=buf.getvalue(), media_type=media, headers=headers)

    @router.post("/api/visor/pjl")
    def post_pjl(
        payload: Dict[str, Any],
        request: Request,
        x_admin_pin: Optional[str] = Header(default=None),
    ) -> Dict[str, Any]:
        _check_pin(x_admin_pin, request)
        cfg = load_visor_config()
        ip = db.get_setting("printer_ip", "").strip()
        if not ip:
            raise HTTPException(400, "IP da impressora não configurado.")
        enable = bool(payload.get("enable"))
        text = str(cfg.get("pjl_text") or "") if enable else ""
        try:
            send_pjl_display_message(ip, text)
        except OSError as exc:
            raise HTTPException(502, f"Erro ao enviar PJL para {ip}: {exc}")
        return {
            "ok": True,
            "message": "Mensagem aplicada na barra da MX611!" if enable else 'Barra restaurada para "Pronta"!',
        }

    return router