import csv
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
from pathlib import Path
from typing import Any, Dict, List, Optional

import qrcode
import uvicorn
from fastapi import FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel

import database as db
import pdf_tools
import scanner_io
from pix_gateway import get_pix_gateway, refund_with_retry
from printer_io import print_pdf_and_audit
from snmp_monitor import PrinterSnapshot, read_printer_snapshot
from tunnel_manager import QuickTunnelManager
from ui import (
    ADMIN_HTML,
    CLIENT_HTML,
    MANIFEST_JSON,
    PARTNER_HTML,
    PARTNER_MANIFEST_JSON,
)

PORT = 8080
TMP_DIR = Path(tempfile.gettempdir()) / "totem_print_jobs"
TMP_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Totem Print MVP - Técnico & Parceiro")
print_lock = threading.Lock()
scan_lock = threading.Lock()
_last_pix_check: Dict[str, float] = {}
_last_keep_awake: float = 0.0
_last_cleanup: float = 0.0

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


def calc_price(total_pages: int, job_type: str = "PDF") -> float:
    if total_pages <= 0:
        return 0.0
    s = db.get_settings()
    if job_type == "SCAN_PDF":
        ps = float(s.get("price_scan_page", "0.50") or 0.50)
        return round(total_pages * ps, 2)
    p1 = float(s.get("price_first_page", "1.50") or 1.50)
    p2 = float(s.get("price_extra_page", "0.75") or 0.75)
    return round(p1 + max(0, total_pages - 1) * p2, 2)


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
    for f in TMP_DIR.glob("*.pdf"):
        try:
            if now - f.stat().st_mtime > 900:
                f.unlink()
        except OSError:
            pass


def require_admin(x_admin_pin: Optional[str]) -> None:
    expected = db.get_setting("admin_pin", "1234")
    if not x_admin_pin or x_admin_pin != expected:
        raise HTTPException(status_code=401, detail="PIN técnico inválido")


def require_partner(x_partner_pin: Optional[str]) -> None:
    partner_pin = db.get_setting("partner_pin", "0000")
    admin_pin = db.get_setting("admin_pin", "1234")
    if not x_partner_pin or x_partner_pin not in (partner_pin, admin_pin):
        raise HTTPException(status_code=401, detail="PIN da loja inválido")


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
    """Gera uma página A4 de diagnóstico técnico com escala de cinza e telemetria."""
    w, h = 1240, 1754
    img = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(img)

    f_title = _load_font(44)
    f_sub = _load_font(28)
    f_body = _load_font(24)

    draw.rectangle([70, 70, w - 70, h - 70], outline=0, width=4)
    draw.text((110, 110), "TOTEM PRINT - PAGINA DE TESTE TECNICO", fill=0, font=f_title)
    draw.line([(110, 180), (w - 110, 180)], fill=0, width=3)

    lines = [
        f"Data / Hora      : {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}",
        f"Ponto / Maquina  : {settings.get('machine_name', '')} ({settings.get('machine_id', '')})",
        f"IP / Protocolo   : {settings.get('printer_ip', '')} ({settings.get('print_protocol', 'ipp').upper()})",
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

    y = 220
    for line in lines:
        draw.text((110, y), line, fill=0, font=f_body)
        y += 42

    # Escala de contraste (0% a 100% preto) para checar fusor / tambor
    y += 40
    draw.text((110, y), "TESTE DE DENSIDADE / CONTRASTE DO TONER:", fill=0, font=f_sub)
    y += 55
    bar_w = (w - 220) // 10
    for i in range(10):
        shade = int(255 - (i + 1) * 25.5)
        x0 = 110 + i * bar_w
        draw.rectangle([x0, y, x0 + bar_w - 8, y + 140], fill=shade, outline=0, width=2)
        draw.text((x0 + 14, y + 152), f"{(i + 1) * 10}%", fill=0, font=f_body)

    # Linhas de alinhamento de margem
    y += 260
    draw.line([(110, y), (w - 110, y)], fill=0, width=2)
    draw.text(
        (110, y + 25),
        "Impressao contabilizada automaticamente como PAGINA_TESTE (sem cobranca).",
        fill=60,
        font=f_body,
    )

    img.save(str(dst_path), "PDF", resolution=150.0)


def _build_low_supply_alerts(snap: PrinterSnapshot, threshold: int = 15) -> List[str]:
    alerts: List[str] = []
    for name, pct in (snap.supplies or {}).items():
        if pct is not None and pct <= threshold:
            alerts.append(f"{name} em {pct}%")
    return alerts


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
    while True:
        try:
            _cleanup_expired_files()
            if not print_lock.locked():
                snap = _refresh_snapshot()
                s = db.get_settings()
                _maybe_send_keep_awake(s)

                if (
                    s.get("machine_mode", "ONLINE") == "ONLINE"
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
                            db.log_counter_deviation(
                                machine_id=s["machine_id"],
                                prev_counter=prev_c,
                                new_counter=snap.life_count,
                                note="Contador subiu fora de job pago e fora do modo manutenção",
                            )
                            db.update_settings({"last_audited_counter": snap.life_count})
                        elif snap.life_count < prev_c:
                            db.update_settings({"last_audited_counter": snap.life_count})
        except Exception:
            pass
        time.sleep(3.0)


@app.on_event("startup")
def on_startup() -> None:
    global tunnel_mgr
    db.init_db()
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
    return CLIENT_HTML


@app.get("/admin", response_class=HTMLResponse)
def admin_page() -> str:
    return ADMIN_HTML


@app.get("/parceiro", response_class=HTMLResponse)
def partner_page() -> str:
    return PARTNER_HTML


@app.get("/manifest.json")
def manifest() -> JSONResponse:
    return JSONResponse(MANIFEST_JSON)


@app.get("/manifest-parceiro.json")
def partner_manifest() -> JSONResponse:
    return JSONResponse(PARTNER_MANIFEST_JSON)


# --- Fluxo do Cliente ---
@app.get("/api/public/status")
def public_status() -> Dict[str, Any]:
    s = db.get_settings()
    snap: PrinterSnapshot = live_state["snapshot"]
    mode = s.get("machine_mode", "ONLINE")

    if mode == "MAINTENANCE":
        available, reason = False, "Máquina em manutenção técnica. Volte em alguns minutos."
    elif live_state["printing_busy"]:
        available, reason = False, "Outra impressão está saindo agora. Aguarde alguns segundos e atualize."
    elif not snap.can_accept_job:
        available, reason = False, f"Impressora indisponível ({snap.block_reason})."
    else:
        available, reason = True, "Pronta"

    return {
        "machine_id": s["machine_id"],
        "machine_name": s["machine_name"],
        "available": available,
        "reason": reason,
        "price_first_page": float(s["price_first_page"]),
        "price_extra_page": float(s["price_extra_page"]),
        "price_scan_page": float(s.get("price_scan_page", "0.50")),
    }


@app.post("/api/jobs/upload")
async def upload_file(file: UploadFile = File(...)) -> Dict[str, Any]:
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "Arquivo vazio.")
    if len(raw) > 40 * 1024 * 1024:
        raise HTTPException(400, "Arquivo muito grande (máximo 40 MB).")

    job_id = uuid.uuid4().hex[:12]
    orig_pdf = TMP_DIR / f"{job_id}_orig.pdf"
    fname = (file.filename or "documento").strip()

    try:
        if raw.lstrip().startswith(b"%PDF-") or fname.lower().endswith(".pdf"):
            orig_pdf.write_bytes(raw)
            total_pages = pdf_tools.count_pdf_pages(orig_pdf)
            job_type = "PDF"
        else:
            total_pages = pdf_tools.image_to_a4_pdf(raw, orig_pdf)
            job_type = "IMAGE"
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
        "total_billable_pages": total_pages,
        "amount": calc_price(total_pages, job_type),
        "status": "DRAFT",
    }
    db.create_job(job)
    return db.get_job(job_id)  # type: ignore


@app.post("/api/jobs/upload-id")
async def upload_id(front: UploadFile = File(...), back: UploadFile = File(...)) -> Dict[str, Any]:
    b1 = await front.read()
    b2 = await back.read()
    if not b1 or not b2:
        raise HTTPException(400, "Envie as duas fotos (frente e verso).")

    job_id = uuid.uuid4().hex[:12]
    orig_pdf = TMP_DIR / f"{job_id}_orig.pdf"
    try:
        pdf_tools.id_front_back_to_a4_pdf(b1, b2, orig_pdf)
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
        "total_billable_pages": 1,
        "amount": calc_price(1, "ID_CARD"),
        "status": "DRAFT",
    }
    db.create_job(job)
    return db.get_job(job_id)  # type: ignore


class ScanReq(BaseModel):
    mode: str = "XEROX"
    source: str = "Platen"
    color: str = "Grayscale8"
    adf_duplex: bool = False
    job_id: Optional[str] = None


@app.post("/api/jobs/scan")
def scan_document(req: ScanReq) -> Dict[str, Any]:
    s = db.get_settings()
    if s.get("machine_mode") == "MAINTENANCE":
        raise HTTPException(503, "Máquina em modo manutenção.")

    if not scan_lock.acquire(blocking=False):
        raise HTTPException(503, "Scanner em uso por outro cliente. Aguarde alguns segundos.")

    try:
        job_type = "SCAN_PDF" if req.mode.upper() == "SCAN_PDF" else "XEROX"
        color = "RGB24" if (job_type == "SCAN_PDF" and req.color == "RGB24") else "Grayscale8"
        source = "Feeder" if req.source == "Feeder" else "Platen"

        try:
            jpegs = scanner_io.scan_from_escl(
                ip=s["printer_ip"].strip(),
                source=source,
                color_mode=color,
                dpi=200,
                adf_duplex=bool(req.adf_duplex) and source == "Feeder",
            )
        except Exception as exc:
            raise HTTPException(502, str(exc))

        if req.job_id:
            existing = db.get_job(req.job_id)
            if not existing or existing["status"] != "DRAFT":
                raise HTTPException(404, "Sessão de scanner expirada. Recomece.")
            orig_pdf = TMP_DIR / f"{existing['id']}_orig.pdf"
            total_pages = scanner_io.images_to_pdf_append(
                jpegs,
                dst_pdf=orig_pdf,
                existing_pdf=orig_pdf,
                enhance_bw=(existing["job_type"] == "XEROX"),
            )
            db.update_job(
                existing["id"],
                orig_pages=total_pages,
                selected_pages=total_pages,
                total_billable_pages=total_pages,
                amount=calc_price(total_pages, existing["job_type"]),
            )
            return db.get_job(existing["id"])  # type: ignore

        job_id = uuid.uuid4().hex[:12]
        orig_pdf = TMP_DIR / f"{job_id}_orig.pdf"
        total_pages = scanner_io.images_to_pdf_append(
            jpegs,
            dst_pdf=orig_pdf,
            enhance_bw=(job_type == "XEROX"),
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
            "total_billable_pages": total_pages,
            "amount": calc_price(total_pages, job_type),
            "status": "DRAFT",
        }
        db.create_job(job)
        return db.get_job(job_id)  # type: ignore
    finally:
        scan_lock.release()


class ConfigureReq(BaseModel):
    page_range: str = ""
    copies: int = 1
    duplex: bool = False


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

    db.update_job(
        job_id,
        page_range=req.page_range.strip(),
        selected_pages=selected_pages,
        copies=copies,
        duplex=1 if duplex else 0,
        total_billable_pages=total_billable,
        amount=calc_price(total_billable, job["job_type"]),
    )
    return db.get_job(job_id)  # type: ignore


@app.post("/api/jobs/{job_id}/pix")
def create_pix_for_job(job_id: str) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "Pedido não encontrado.")

    s = db.get_settings()
    if s.get("machine_mode") == "MAINTENANCE":
        raise HTTPException(503, "Máquina entrou em modo manutenção.")

    if job["job_type"] != "SCAN_PDF":
        if live_state["printing_busy"]:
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
        orig_pdf.unlink(missing_ok=True)
    except Exception as exc:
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
        raise HTTPException(502, str(exc))

    db.update_job(
        job_id,
        status="AWAITING_PAYMENT",
        pix_txid=charge.txid,
        pix_code=charge.copia_e_cola,
    )
    out = db.get_job(job_id)  # type: ignore
    out["pix_mode"] = charge.mode
    out["pix_qr_svg"] = build_qr_svg(charge.copia_e_cola, px=180)
    return out


def _trigger_print_if_unclaimed(job_id: str, reason_msg: str, e2e_id: str = "") -> None:
    if db.claim_job_paid(job_id, reason_msg, e2e_id=e2e_id):
        threading.Thread(target=_execute_print_job, args=(job_id,), daemon=True).start()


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

            res = print_pdf_and_audit(
                ip=s["printer_ip"].strip(),
                pdf_path=str(print_pdf),
                expected_pages=expected_per_copy,
                copies=copies,
                duplex=duplex,
                job_id=job_id,
                community=s.get("snmp_community", "public").strip() or "public",
                protocol=s.get("print_protocol", "ipp"),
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
            else:
                gw = get_pix_gateway(s)
                refund = refund_with_retry(
                    gw,
                    txid=job.get("pix_txid") or job_id,
                    e2e_id=job.get("pix_e2e_id") or "",
                    amount=float(job["amount"]),
                    reason=res.status,
                )
                db.update_job(
                    job_id,
                    status="REFUNDED" if refund.success else "REFUND_ERROR",
                    count_before=res.count_before,
                    count_after=res.count_after,
                    actual_delta=res.actual_delta,
                    message=f"{res.message} | {refund.message}",
                )
        finally:
            cleanup_job_files(job_id)
            live_state["printing_busy"] = False
            _refresh_snapshot()


@app.get("/api/jobs/{job_id}/download")
def download_scanned_pdf(job_id: str) -> FileResponse:
    job = db.get_job(job_id)
    if not job or job["job_type"] != "SCAN_PDF" or job["status"] != "COMPLETED":
        raise HTTPException(403, "PDF não liberado para download.")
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
        if job and job["status"] == "AWAITING_PAYMENT":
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
            if job and job["status"] == "AWAITING_PAYMENT":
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
    return job


# --- Rotas Admin (Técnico) ---
class PinLoginReq(BaseModel):
    pin: str


@app.post("/api/admin/login")
def admin_login(req: PinLoginReq) -> Dict[str, bool]:
    if req.pin.strip() != db.get_setting("admin_pin", "1234"):
        raise HTTPException(401, "PIN técnico incorreto")
    return {"ok": True}


@app.get("/api/admin/settings")
def admin_get_settings(x_admin_pin: Optional[str] = Header(default=None)) -> Dict[str, str]:
    require_admin(x_admin_pin)
    return db.get_settings()


@app.post("/api/admin/settings")
def admin_save_settings(
    payload: Dict[str, Any],
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(x_admin_pin)
    allowed = {
        "machine_name",
        "machine_id",
        "printer_ip",
        "snmp_community",
        "price_first_page",
        "price_extra_page",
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
    }
    clean = {k: v for k, v in payload.items() if k in allowed}
    db.update_settings(clean)
    _refresh_snapshot()
    return {"ok": True}


@app.post("/api/admin/test-page")
def admin_print_test_page(
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """Dispara 1 página de diagnóstico A4 contabilizada como manutenção técnica."""
    require_admin(x_admin_pin)
    if not print_lock.acquire(blocking=False):
        raise HTTPException(409, "Impressora ocupada no momento. Aguarde concluir o pedido atual.")

    tmp_pdf = TMP_DIR / f"testpage_{uuid.uuid4().hex[:8]}.pdf"
    live_state["printing_busy"] = True
    try:
        s = db.get_settings()
        snap = _refresh_snapshot()
        generate_test_page_pdf(tmp_pdf, s, snap)
        res = print_pdf_and_audit(
            ip=s["printer_ip"].strip(),
            pdf_path=str(tmp_pdf),
            expected_pages=1,
            copies=1,
            duplex=False,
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
    period: str = Query(default="month"),
    x_admin_pin: Optional[str] = Header(default=None),
) -> Response:
    require_admin(x_admin_pin)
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
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(x_admin_pin)
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "Pedido não encontrado.")
    s = db.get_settings()
    gw = get_pix_gateway(s)
    res = refund_with_retry(
        gw,
        txid=job.get("pix_txid") or job_id,
        e2e_id=job.get("pix_e2e_id") or "",
        amount=float(job["amount"]),
        reason="ADMIN_RETRY",
    )
    if res.success:
        db.update_job(job_id, status="REFUNDED", message=res.message)
    return {"ok": res.success, "message": res.message}


class MaintenanceReq(BaseModel):
    enable: bool
    reason: str = "MANUTENCAO"


@app.post("/api/admin/maintenance")
def admin_maintenance(
    req: MaintenanceReq,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(x_admin_pin)
    snap = _refresh_snapshot()
    s = db.get_settings()
    active = db.get_active_maintenance()

    if req.enable:
        if not active:
            db.start_maintenance(s["machine_id"], req.reason, snap.life_count)
    else:
        if active:
            db.finish_maintenance(int(active["id"]), snap.life_count)
        else:
            db.update_settings({"machine_mode": "ONLINE"})

    return {"ok": True, "machine_mode": db.get_setting("machine_mode")}


@app.get("/api/admin/dashboard")
def admin_dashboard(
    period: str = Query(default="month"),
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_admin(x_admin_pin)
    s = db.get_settings()
    base = get_effective_base_url(s)
    client_url = f"{base}/p/{s['machine_id']}"
    partner_url = f"{base}/parceiro"
    snap: PrinterSnapshot = live_state["snapshot"]

    return {
        "machine_name": s["machine_name"],
        "machine_mode": s.get("machine_mode", "ONLINE"),
        "pix_mode": s.get("pix_mode", "MOCK"),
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
def partner_login(req: PinLoginReq) -> Dict[str, bool]:
    pin = req.pin.strip()
    if pin not in (db.get_setting("partner_pin", "0000"), db.get_setting("admin_pin", "1234")):
        raise HTTPException(401, "PIN da loja incorreto")
    return {"ok": True}


@app.get("/api/partner/dashboard")
def partner_dashboard(
    period: str = Query(default="month"),
    x_partner_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    require_partner(x_partner_pin)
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
            s.get("machine_mode", "ONLINE"),
            live_state["printing_busy"],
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