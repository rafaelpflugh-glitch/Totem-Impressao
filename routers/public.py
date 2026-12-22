import time
import uuid
from typing import Any, Dict, Optional

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel

import alerts
import database as db
import pdf_tools
import scanner_io
import security
import ui
from config import MAX_UPLOAD_BYTES
from logger import get_logger
from pix_gateway import get_pix_gateway
from services.maintenance import cleanup_job_files
from services.print_worker import _trigger_print_if_unclaimed, pix_create_lock, print_lock
from services.state import (
    _last_pix_check,
    _render_pwa_icon_png,
    build_qr_svg,
    calc_price,
    get_effective_base_url,
    get_tmp_dir,
    is_maintenance_active,
    live_state,
    resolve_runtime,
    scan_lock,
)
from services.watchdog import _refresh_snapshot
from snmp_monitor import PrinterSnapshot
from ui import CLIENT_MANIFEST_JSON, MANIFEST_JSON, PARTNER_MANIFEST_JSON, SERVICE_WORKER_JS

router = APIRouter()
logger = get_logger(__name__)


class ScanReq(BaseModel):
    mode: str = "XEROX"
    source: str = "Feeder"
    color: str = "Grayscale8"
    adf_duplex: bool = False
    job_id: Optional[str] = None
    presence_code: str = ""


class ConfigureReq(BaseModel):
    page_range: str = ""
    copies: int = 1
    duplex: bool = False
    color_mode: Optional[str] = None


# --- Páginas Públicas e PWA ---
@router.get("/", response_class=HTMLResponse)
@router.get("/p/{machine_id}", response_class=HTMLResponse)
def client_page(machine_id: str = "") -> str:
    return ui.render_client_html()


@router.get("/manifest.json")
def manifest() -> JSONResponse:
    return JSONResponse(MANIFEST_JSON, media_type="application/manifest+json")


@router.get("/manifest-parceiro.json")
def partner_manifest() -> JSONResponse:
    return JSONResponse(PARTNER_MANIFEST_JSON, media_type="application/manifest+json")


@router.get("/manifest-cliente.json")
def client_manifest(machine_id: str = Query(default="")) -> JSONResponse:
    s = db.get_settings()
    data = dict(CLIENT_MANIFEST_JSON)
    m_name = (s.get("machine_name") or "Totem Print").strip()
    data["name"] = f"{m_name} — Impressão Expressa"
    data["short_name"] = m_name[:12] if len(m_name) <= 12 else "Totem Print"
    if machine_id:
        data["start_url"] = f"/p/{machine_id}"
    return JSONResponse(data, media_type="application/manifest+json")


@router.get("/sw.js")
def service_worker() -> Response:
    return Response(
        content=SERVICE_WORKER_JS,
        media_type="application/javascript; charset=utf-8",
        headers={
            "Service-Worker-Allowed": "/",
            "Cache-Control": "no-cache, no-store, must-revalidate",
        },
    )


@router.get("/icon-192.png")
def icon_192() -> Response:
    return Response(
        content=_render_pwa_icon_png(192, False),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/icon-512.png")
def icon_512() -> Response:
    return Response(
        content=_render_pwa_icon_png(512, False),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/icon-maskable-512.png")
def icon_maskable_512() -> Response:
    return Response(
        content=_render_pwa_icon_png(512, True),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/apple-touch-icon.png")
def apple_touch_icon() -> Response:
    return Response(
        content=_render_pwa_icon_png(180, False),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.post("/share-target")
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
    if not raw or len(raw) > MAX_UPLOAD_BYTES:
        return RedirectResponse(url="/?share_err=size", status_code=303)

    job_id = uuid.uuid4().hex[:12]
    orig_pdf = get_tmp_dir() / f"{job_id}_orig.pdf"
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


@router.get("/health")
def health_check() -> Dict[str, Any]:
    s = db.get_settings()
    return {
        "status": "ok",
        "machine_id": s.get("machine_id"),
        "printer_online": bool(live_state["snapshot"].online),
    }


# --- APIs Públicas do Cliente ---
@router.get("/api/public/status")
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


@router.post("/api/jobs/upload")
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
    if len(raw) > MAX_UPLOAD_BYTES:
        mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        raise HTTPException(400, f"Arquivo muito grande (máximo {mb} MB).")

    job_id = uuid.uuid4().hex[:12]
    orig_pdf = get_tmp_dir() / f"{job_id}_orig.pdf"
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


@router.post("/api/jobs/upload-id")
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
    if len(b1) > MAX_UPLOAD_BYTES or len(b2) > MAX_UPLOAD_BYTES:
        mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        raise HTTPException(400, f"Cada foto deve ter no máximo {mb} MB.")

    job_id = uuid.uuid4().hex[:12]
    orig_pdf = get_tmp_dir() / f"{job_id}_orig.pdf"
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


@router.post("/api/jobs/scan")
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

        tmp_dir = get_tmp_dir()
        if req.job_id:
            existing = db.get_job(req.job_id)
            if not existing or existing["status"] != "DRAFT":
                raise HTTPException(404, "Sessão de scanner expirada. Recomece.")
            orig_pdf = tmp_dir / f"{existing['id']}_orig.pdf"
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
        orig_pdf = tmp_dir / f"{job_id}_orig.pdf"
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


@router.post("/api/jobs/{job_id}/configure")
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


@router.post("/api/jobs/{job_id}/pix")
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

        tmp_dir = get_tmp_dir()
        orig_pdf = tmp_dir / f"{job_id}_orig.pdf"
        print_pdf = tmp_dir / f"{job_id}_print.pdf"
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
            gw = resolve_runtime("get_pix_gateway", get_pix_gateway)(s)
            charge = gw.create_charge(
                job_id=job_id,
                amount=float(job["amount"]),
                description=f"{job['job_type']} {job['total_billable_pages']} pag - {s['machine_name']}",
                webhook_url=webhook_url,
            )
        except Exception as exc:
            print_pdf.unlink(missing_ok=True)
            logger.error("job=%s falha ao gerar cobrança Pix: %s", job_id, exc)
            raise HTTPException(502, str(exc))

        db.update_job(
            job_id,
            status="AWAITING_PAYMENT",
            pix_txid=charge.txid,
            pix_code=charge.copia_e_cola,
        )
        orig_pdf.unlink(missing_ok=True)
        out = db.get_job(job_id)  # type: ignore
        out["pix_mode"] = charge.mode
        out["pix_qr_svg"] = build_qr_svg(charge.copia_e_cola, px=180)
        return out


@router.get("/api/jobs/{job_id}/download")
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
    pdf_file = get_tmp_dir() / f"{job_id}_print.pdf"
    if not pdf_file.exists():
        raise HTTPException(410, "PDF expirado por segurança (LGPD).")
    return FileResponse(
        path=str(pdf_file),
        media_type="application/pdf",
        filename=f"digitalizacao_{job_id}.pdf",
    )


@router.get("/api/jobs/{job_id}")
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
                    gw = resolve_runtime("get_pix_gateway", get_pix_gateway)(s)
                    st = gw.check_status(job["pix_txid"])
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
