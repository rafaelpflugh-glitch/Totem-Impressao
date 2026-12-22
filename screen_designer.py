import hmac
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
        cfg["footer"] = db.get_setting("machine_name", "Totem Print")
    return cfg


def save_visor_config(updates: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_visor_config()
    for k in DEFAULT_VISOR_CONFIG.keys():
        if k in updates:
            cfg[k] = updates[k]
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
    safe_msg = (message or "").replace('"', "'").strip()[:40]
    uel = b"\x1b%-12345X"
    cmd = uel + f'@PJL\r\n@PJL RDYMSG DISPLAY="{safe_msg}"\r\n'.encode("latin-1", errors="ignore") + uel
    with socket.create_connection((ip, 9100), timeout=5.0) as sock:
        sock.sendall(cmd)


VISOR_HTML = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Editor do Visor da Impressora</title>
  <style>
    :root {
      --bg: #090b10; --card: #12161f; --surface: #181e2a;
      --border: rgba(255,255,255,0.08); --border-strong: rgba(255,255,255,0.16);
      --text: #f3f6fc; --muted: #8f9bb3; --accent: #3b82f6; --green: #10b981;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0; padding: 18px 16px 40px; min-height: 100vh;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at top right, #141c2f 0%, var(--bg) 55%);
      color: var(--text);
    }
    .wrap { max-width: 1080px; margin: 0 auto; display: grid; gap: 16px; }
    .top {
      display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;
      background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 14px 18px;
    }
    h1 { margin: 0; font-size: 1.15rem; }
    h2 { margin: 0 0 12px; font-size: 0.85rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
    .grid { display: grid; grid-template-columns: minmax(320px, 1fr) minmax(320px, 1.1fr); gap: 16px; align-items: start; }
    @media (max-width: 840px) { .grid { grid-template-columns: 1fr; } }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 16px; }
    .row { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
    .field { display: flex; flex-direction: column; gap: 5px; flex: 1; min-width: 120px; }
    label { font-size: 0.76rem; font-weight: 600; color: var(--muted); }
    input[type="text"], input[type="number"], input[type="password"] {
      background: var(--surface); border: 1px solid var(--border-strong);
      border-radius: 9px; color: var(--text); padding: 9px 11px; font-size: 0.88rem; outline: none;
    }
    .btn {
      background: var(--green); color: #fff; border: none; border-radius: 9px;
      padding: 10px 14px; font-size: 0.85rem; font-weight: 700; cursor: pointer; text-decoration: none;
      display: inline-flex; align-items: center; justify-content: center; gap: 6px;
    }
    .btn.sec { background: var(--surface); color: var(--text); border: 1px solid var(--border-strong); font-weight: 600; }
    .btn.acc { background: var(--accent); }
    .btn.warn { background: #d97706; }
    .switch-row {
      display: flex; justify-content: space-between; align-items: center;
      background: var(--surface); border: 1px solid var(--border-strong);
      border-radius: 10px; padding: 11px 13px; margin-bottom: 12px; cursor: pointer;
    }
    .preview-box {
      background: #05070b; border: 1px solid var(--border-strong); border-radius: 12px;
      padding: 12px; text-align: center;
    }
    .preview-box img { max-width: 100%; height: auto; border-radius: 6px; border: 1px solid rgba(255,255,255,0.15); }
    .hidden { display: none !important; }
    .msg { font-size: 0.84rem; color: #34d399; margin-top: 8px; min-height: 20px; }
  </style>
</head>
<body>
  <div id="loginBox" class="wrap" style="max-width:340px; margin-top:70px;">
    <div class="card">
      <h1 style="margin-bottom:8px;">Editor do Visor</h1>
      <div class="field" style="margin-bottom:12px;">
        <label>PIN Técnico (/admin)</label>
        <input id="pinIn" type="password" inputmode="numeric" onkeydown="if(event.key==='Enter') login()" />
      </div>
      <button class="btn" style="width:100%;" onclick="login()">Entrar</button>
      <div id="loginErr" style="color:#f87171; font-size:0.82rem; margin-top:8px;"></div>
    </div>
  </div>

  <div id="appBox" class="wrap hidden">
    <div class="top">
      <div>
        <h1>Editor do Visor da Impressora</h1>
        <div style="font-size:0.78rem; color:var(--muted);">Ao salvar/baixar, atualiza também tela_mx611.jpg e tela_mx611.png na pasta do projeto</div>
      </div>
      <div style="display:flex; gap:8px;">
        <button class="btn acc" onclick="saveAndPreview()">Salvar e Atualizar Preview</button>
        <a class="btn sec" href="/admin">Voltar ao /admin</a>
      </div>
    </div>

    <div class="grid">
      <div class="card">
        <h2>Controle &amp; Tamanho</h2>
        <label class="switch-row">
          <div>
            <strong>Habilitar Modo QR Code no Visor</strong>
            <div style="font-size:0.75rem; color:var(--muted);">Desmarque para gerar tela de uso interno</div>
          </div>
          <input id="fEnabled" type="checkbox" style="width:20px; height:20px;" onchange="saveAndPreview()" />
        </label>

        <div class="row">
          <button class="btn sec" onclick="applyPreset(800, 360, 0, 0, 270)">MX611 Miolo (800×360)</button>
          <button class="btn sec" onclick="applyPreset(800, 390, 0, 0, 290)">MX611 Largo (800×390)</button>
          <button class="btn sec" onclick="applyPreset(480, 272, 0, 0, 190)">MX621 (480×272)</button>
        </div>

        <div class="row">
          <div class="field"><label>Largura (px)</label><input id="fW" type="number" oninput="debounceSave()" /></div>
          <div class="field"><label>Altura (px)</label><input id="fH" type="number" oninput="debounceSave()" /></div>
          <div class="field"><label>Tamanho QR (px)</label><input id="fQr" type="number" oninput="debounceSave()" /></div>
        </div>
        <div class="row">
          <div class="field"><label>Margem Topo</label><input id="fTop" type="number" oninput="debounceSave()" /></div>
          <div class="field"><label>Margem Base</label><input id="fBot" type="number" oninput="debounceSave()" /></div>
        </div>

        <h2 style="margin-top:14px;">Textos da Tela</h2>
        <div class="row">
          <div class="field"><label>Selo verde</label><input id="fBadge" type="text" oninput="debounceSave()" /></div>
          <div class="field"><label>Rodapé</label><input id="fFooter" type="text" oninput="debounceSave()" /></div>
        </div>
        <div class="row">
          <div class="field"><label>Linha 1</label><input id="fL1" type="text" oninput="debounceSave()" /></div>
          <div class="field"><label>Linha 2 (verde)</label><input id="fL2" type="text" oninput="debounceSave()" /></div>
          <div class="field"><label>Linha 3</label><input id="fL3" type="text" oninput="debounceSave()" /></div>
        </div>
        <div class="row">
          <div class="field"><label>Item 1</label><input id="fB1" type="text" oninput="debounceSave()" /></div>
          <div class="field"><label>Item 2</label><input id="fB2" type="text" oninput="debounceSave()" /></div>
        </div>
        <div class="row">
          <div class="field"><label>Item 3</label><input id="fB3" type="text" oninput="debounceSave()" /></div>
          <div class="field"><label>Legenda abaixo do QR</label><input id="fHint" type="text" oninput="debounceSave()" /></div>
        </div>

        <h2 style="margin-top:14px;">Barra de Status da Impressora (PJL)</h2>
        <div class="row">
          <div class="field" style="flex:2;"><label>Texto na barra superior da MX611</label><input id="fPjl" type="text" maxlength="40" /></div>
          <button class="btn acc" onclick="pushPjl(true)">Enviar texto p/ barra</button>
          <button class="btn warn" onclick="pushPjl(false)">Restaurar "Pronta"</button>
        </div>
        <div class="msg" id="statusMsg"></div>
      </div>

      <div class="card">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; gap:8px; flex-wrap:wrap;">
          <h2 style="margin:0;" id="previewTitle">Preview em Tempo Real</h2>
          <label style="display:flex; align-items:center; gap:6px; cursor:pointer;">
            <input id="fGuides" type="checkbox" onchange="refreshPreview()" /> Mostrar guias
          </label>
        </div>
        <div class="preview-box">
          <img id="previewImg" alt="Preview do visor" />
        </div>
        <div class="row" style="margin-top:14px;">
          <button class="btn" style="flex:1;" onclick="downloadImg('jpg')">Salvar &amp; Baixar JPG</button>
          <button class="btn acc" style="flex:1;" onclick="downloadImg('png')">Salvar &amp; Baixar PNG</button>
        </div>
        <div style="font-size:0.78rem; color:var(--muted); margin-top:6px;">
          Importante: depois de baixar/salvar, suba o arquivo atualizado no EWS da MX611 (Configurações gerais → Imagem de fundo personalizada) e clique em Enviar.
        </div>
      </div>
    </div>
  </div>

  <script>
    let pin = sessionStorage.getItem("totem_admin_pin") || "";
    let timer = null;

    async function login() {
      const p = document.getElementById("pinIn").value.trim();
      const res = await fetch("/api/admin/login", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({ pin: p }),
      });
      if (!res.ok) { document.getElementById("loginErr").textContent = "PIN incorreto"; return; }
      pin = p;
      sessionStorage.setItem("totem_admin_pin", p);
      init();
    }

    async function init() {
      const res = await fetch("/api/visor/config", { headers: { "X-Admin-Pin": pin } });
      if (res.status === 401) {
        pin = "";
        document.getElementById("loginBox").classList.remove("hidden");
        document.getElementById("appBox").classList.add("hidden");
        return;
      }
      const c = await res.json();
      document.getElementById("loginBox").classList.add("hidden");
      document.getElementById("appBox").classList.remove("hidden");

      document.getElementById("fEnabled").checked = Boolean(c.enabled);
      document.getElementById("fW").value = c.width;
      document.getElementById("fH").value = c.height;
      document.getElementById("fTop").value = c.pad_top;
      document.getElementById("fBot").value = c.pad_bottom;
      document.getElementById("fQr").value = c.qr_size;
      document.getElementById("fBadge").value = c.badge;
      document.getElementById("fL1").value = c.line1;
      document.getElementById("fL2").value = c.line2;
      document.getElementById("fL3").value = c.line3;
      document.getElementById("fB1").value = c.bullet1;
      document.getElementById("fB2").value = c.bullet2;
      document.getElementById("fB3").value = c.bullet3;
      document.getElementById("fHint").value = c.qr_hint;
      document.getElementById("fFooter").value = c.footer;
      document.getElementById("fPjl").value = c.pjl_text || "";
      refreshPreview();
    }

    function applyPreset(w, h, top, bot, qr) {
      document.getElementById("fW").value = w;
      document.getElementById("fH").value = h;
      document.getElementById("fTop").value = top;
      document.getElementById("fBot").value = bot;
      document.getElementById("fQr").value = qr;
      saveAndPreview();
    }

    function debounceSave() {
      clearTimeout(timer);
      timer = setTimeout(saveAndPreview, 300);
    }

    async function saveAndPreview() {
      clearTimeout(timer);
      const payload = {
        enabled: document.getElementById("fEnabled").checked,
        width: parseInt(document.getElementById("fW").value, 10) || 800,
        height: parseInt(document.getElementById("fH").value, 10) || 360,
        pad_top: parseInt(document.getElementById("fTop").value, 10) || 0,
        pad_bottom: parseInt(document.getElementById("fBot").value, 10) || 0,
        qr_size: parseInt(document.getElementById("fQr").value, 10) || 270,
        badge: document.getElementById("fBadge").value,
        line1: document.getElementById("fL1").value,
        line2: document.getElementById("fL2").value,
        line3: document.getElementById("fL3").value,
        bullet1: document.getElementById("fB1").value,
        bullet2: document.getElementById("fB2").value,
        bullet3: document.getElementById("fB3").value,
        qr_hint: document.getElementById("fHint").value,
        footer: document.getElementById("fFooter").value,
        pjl_text: document.getElementById("fPjl").value,
      };
      const res = await fetch("/api/visor/config", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Pin": pin },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        const now = new Date().toLocaleTimeString("pt-BR");
        document.getElementById("statusMsg").textContent =
          `Salvo (${payload.width}x${payload.height}) às ${now} — tela_mx611.jpg/.png atualizados!`;
        document.getElementById("previewTitle").textContent =
          `Preview (${payload.width}×${payload.height})`;
      }
      refreshPreview();
    }

    function refreshPreview() {
      const g = document.getElementById("fGuides").checked ? "1" : "0";
      document.getElementById("previewImg").src =
        `/api/visor/image?fmt=png&guides=${g}&pin=${encodeURIComponent(pin)}&t=${Date.now()}`;
    }

    async function downloadImg(fmt) {
      await saveAndPreview();
      window.location.href =
        `/api/visor/image?fmt=${fmt}&guides=0&download=1&pin=${encodeURIComponent(pin)}&t=${Date.now()}`;
    }

    async function pushPjl(enable) {
      await saveAndPreview();
      const res = await fetch("/api/visor/pjl", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Pin": pin },
        body: JSON.stringify({ enable }),
      });
      const d = await res.json();
      document.getElementById("statusMsg").textContent = d.message || d.detail || "";
    }

    if (pin) init();
  </script>
</body>
</html>
"""


def create_router(get_client_url: Callable[[], str]) -> APIRouter:
    router = APIRouter()

    def _check_pin(pin_val: Optional[str], request: Request) -> None:
        ip = security.get_client_ip(request)
        security.pin_guard.assert_not_locked("admin", ip)
        expected = db.get_setting("admin_pin", "1234")
        if not pin_val or not hmac.compare_digest(pin_val, expected):
            security.pin_guard.record_failure("admin", ip)
            raise HTTPException(401, "PIN inválido")
        security.pin_guard.record_success("admin", ip)

    @router.get("/visor", response_class=HTMLResponse)
    def visor_page() -> str:
        return VISOR_HTML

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
        pin: Optional[str] = Query(default=None),
        x_admin_pin: Optional[str] = Header(default=None),
    ) -> Response:
        _check_pin(x_admin_pin or pin, request)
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