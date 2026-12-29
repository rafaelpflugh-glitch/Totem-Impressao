import threading
import time
import uuid
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel

import alerts
import database as db
import pdf_tools
import scanner_io
import security
import ui
from config import HEALTH_STALE_S, MAX_PARALLEL_CONVERSIONS, MAX_PDF_PAGES, MAX_TMP_BYTES, MAX_UPLOAD_BYTES
from logger import get_logger
from pix_gateway import get_pix_gateway
from services.maintenance import cleanup_job_files
from services.pix_reconcile import check_payment
from printer_io import preflight_pdf
from services.print_worker import pix_create_lock, print_lock
from services.retained import retained_jobs
from services.state import (
    _render_pwa_icon_png,
    build_qr_svg,
    calc_price,
    get_effective_base_url,
    get_tmp_dir,
    is_maintenance_active,
    live_state,
    public_block_reason,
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


# Só isto vai para o celular: txid, e2e, contadores e mensagens técnicas ficam no /admin
_PUBLIC_JOB_FIELDS = (
    "id", "filename", "job_type", "orig_pages", "page_range", "selected_pages", "copies",
    "duplex", "color_mode", "total_billable_pages", "amount", "status", "message", "pix_code",
)


def public_job_view(job: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: job.get(k) for k in _PUBLIC_JOB_FIELDS}
    status = job["status"]
    if status == "COMPLETED" and job["job_type"] == "SCAN_PDF":
        out["download_token"] = job.get("download_token") or ""
    if status == "AWAITING_PAYMENT":
        limit = db.get_pix_expire_minutes() * 60
        age = (datetime.now() - datetime.strptime(job["updated_at"], "%Y-%m-%d %H:%M:%S")).total_seconds()
        out["pix_expires_in"] = max(0, int(limit - age))
        out["pix_mode"] = (job.get("pix_mode") or db.get_setting("pix_mode", "MOCK")).upper()
        if job.get("pix_code"):
            out["pix_qr_svg"] = build_qr_svg(job["pix_code"], px=180)
    elif status == "REFUNDED":
        back = job.get("refund_amount")
        back = float(job["amount"]) if back is None else float(back)
        value = f"R$ {back:.2f}".replace(".", ",")
        if back < float(job["amount"]):
            out["message"] = f"Nem todas as folhas saíram. Devolvemos {value} pelas que faltaram, no mesmo Pix."
        else:
            out["message"] = f"Não foi possível concluir o pedido. Devolvemos {value} no mesmo Pix."
    elif status not in ("PRINTING", "DRAFT"):
        out["message"] = ""
    return out


_conversion_slots = threading.BoundedSemaphore(MAX_PARALLEL_CONVERSIONS)
HELD_MESSAGE = "A impressora está terminando o pedido de outro cliente. Tente novamente em instantes."


def _in_conversion_slot(fn, *args):
    """Limita conversões simultâneas e o disco usado, para uma enxurrada de envios não derrubar o totem."""
    used = sum(p.stat().st_size for p in get_tmp_dir().glob("*.pdf") if p.exists())
    if used > MAX_TMP_BYTES or not _conversion_slots.acquire(timeout=25):
        raise HTTPException(503, "Muitos envios ao mesmo tempo. Tente novamente em um minuto.")
    try:
        return fn(*args)
    finally:
        _conversion_slots.release()


def _setting_number(settings: Dict[str, str], key: str) -> float:
    try:
        return float(settings.get(key) or db.DEFAULT_SETTINGS[key])
    except ValueError:
        return float(db.DEFAULT_SETTINGS[key])


def _check_order_size(total_pages: int, settings: Dict[str, str]) -> None:
    limit = int(_setting_number(settings, "max_pages_per_order"))
    if total_pages > limit:
        raise HTTPException(400, f"O limite é de {limit} páginas por pedido. Divida em mais de um pedido.")


async def _read_limited(file: UploadFile) -> bytes:
    """Lê no máximo o limite + 1 byte: arquivo gigante não chega a ocupar a memória."""
    return await file.read(MAX_UPLOAD_BYTES + 1)


def _create_upload_job(raw: bytes, fname: str) -> Tuple[Dict[str, Any], Optional[str]]:
    """Valida, converte para A4 e grava o rascunho. Usado pelo upload e pelo compartilhar do PWA."""
    job_id = uuid.uuid4().hex[:12]
    orig_pdf = get_tmp_dir() / f"{job_id}_orig.pdf"
    supports_color = db.get_setting("printer_supports_color", "0") == "1"
    default_color = "color" if supports_color else "bw"
    low_res_warning: Optional[str] = None
    try:
        pdf_tools.validate_upload_filename(fname)
        if raw.lstrip()[:5] == b"%PDF-" or fname.lower().endswith(".pdf"):
            orig_pdf.write_bytes(raw)
            total_pages = pdf_tools.count_pdf_pages(orig_pdf)
            job_type = "PDF"
        else:
            _, _, low_res_warning = pdf_tools.inspect_image_resolution(raw)
            total_pages = pdf_tools.image_to_a4_pdf(
                raw, orig_pdf, color_mode="color" if supports_color else "gray"
            )
            job_type = "IMAGE"
    except Exception:
        cleanup_job_files(job_id)
        raise

    db.create_job(
        {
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
    )
    return db.get_job(job_id), low_res_warning  # type: ignore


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
    m_name = (s.get("machine_name") or "PrintFácil").strip()
    data["name"] = f"{m_name} — Impressão Expressa"
    data["short_name"] = m_name[:12] if len(m_name) <= 12 else "PrintFácil"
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
    raw = await _read_limited(file)
    if not raw or len(raw) > MAX_UPLOAD_BYTES:
        return RedirectResponse(url="/?share_err=size", status_code=303)

    fname = (file.filename or "arquivo_compartilhado").strip()
    try:
        job, _ = await run_in_threadpool(_in_conversion_slot, _create_upload_job, raw, fname)
    except Exception as exc:
        logger.warning("Compartilhamento recusado: %s", exc)
        return RedirectResponse(url="/?share_err=invalid", status_code=303)
    return RedirectResponse(url=f"/?job={job['id']}&shared=1", status_code=303)


@router.get("/health")
def health_check() -> Any:
    s = db.get_settings()
    now = time.monotonic()
    # Laço interno travado: responde 503 para o supervisor reiniciar o servidor
    if any(now - live_state.get(k, now) > HEALTH_STALE_S for k in ("beat_watchdog", "beat_reconcile")):
        return JSONResponse({"status": "travado"}, status_code=503)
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
    elif retained_jobs():
        available, reason = False, HELD_MESSAGE
    elif not snap.can_accept_job:
        available, reason = False, public_block_reason(snap)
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
    raw = await _read_limited(file)
    if not raw:
        raise HTTPException(400, "Arquivo vazio.")
    if len(raw) > MAX_UPLOAD_BYTES:
        mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        raise HTTPException(400, f"Arquivo muito grande (máximo {mb} MB).")

    fname = (file.filename or "documento").strip()
    try:
        # Em outra thread: converter uma foto grande não pode travar os outros clientes
        job, low_res_warning = await run_in_threadpool(_in_conversion_slot, _create_upload_job, raw, fname)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Falha ao processar upload")
        raise HTTPException(400, "Não foi possível ler este arquivo. Tente enviar em PDF ou foto.")
    out = public_job_view(job)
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
    b1 = await _read_limited(front)
    b2 = await _read_limited(back)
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

    def _build() -> Optional[str]:
        _, _, w1 = pdf_tools.inspect_image_resolution(b1)
        _, _, w2 = pdf_tools.inspect_image_resolution(b2)
        pdf_tools.id_front_back_to_a4_pdf(
            b1, b2, orig_pdf, color_mode="color" if supports_color else "gray"
        )
        return w1 or w2

    try:
        low_res_warning = await run_in_threadpool(_in_conversion_slot, _build)
    except ValueError as exc:
        cleanup_job_files(job_id)
        raise HTTPException(400, str(exc))
    except HTTPException:
        raise
    except Exception:
        cleanup_job_files(job_id)
        logger.exception("Falha ao montar frente e verso")
        raise HTTPException(400, "Não foi possível ler as fotos. Tente fotografar novamente.")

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
    out = public_job_view(db.get_job(job_id))  # type: ignore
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

    if req.job_id:
        # Só continua sessão aberta pelo próprio scanner. Sem isto, um PDF enviado de longe
        # serviria de atalho para acionar o scanner sem o código de presença.
        previous = db.get_job(req.job_id)
        if (
            not previous
            or previous["status"] != "DRAFT"
            or previous["job_type"] not in ("XEROX", "SCAN_PDF")
            or not (get_tmp_dir() / f"{previous['id']}_orig.pdf").exists()
        ):
            raise HTTPException(404, "Sessão de scanner expirada. Recomece.")
        if int(previous["orig_pages"]) >= MAX_PDF_PAGES:
            raise HTTPException(400, f"Limite de {MAX_PDF_PAGES} páginas por pedido atingido.")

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
        except Exception:
            logger.exception("Falha inesperada no scanner")
            raise HTTPException(502, "Não foi possível digitalizar agora. Tente novamente.")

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
            saved = db.update_job_if_status(
                existing["id"],
                "DRAFT",
                orig_pages=total_pages,
                selected_pages=total_pages,
                total_billable_pages=total_pages,
                amount=calc_price(total_pages, existing["job_type"], ex_color),
            )
            if not saved:
                raise HTTPException(409, "Este pedido já foi para o pagamento.")
            return public_job_view(db.get_job(existing["id"]))  # type: ignore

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
        return public_job_view(db.get_job(job_id))  # type: ignore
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
    if job["job_type"] != "SCAN_PDF":
        _check_order_size(total_billable, db.get_settings())
    duplex = (job["job_type"] != "SCAN_PDF") and bool(req.duplex) and selected_pages > 1

    supports_color = db.get_setting("printer_supports_color", "0") == "1"
    requested_color = (req.color_mode or job.get("color_mode") or "bw").lower()
    color_mode = "color" if (supports_color and requested_color == "color" and job["job_type"] != "SCAN_PDF") else "bw"

    saved = db.update_job_if_status(
        job_id,
        "DRAFT",
        page_range=req.page_range.strip()[:200],
        selected_pages=selected_pages,
        copies=copies,
        duplex=1 if duplex else 0,
        color_mode=color_mode,
        total_billable_pages=total_billable,
        amount=calc_price(total_billable, job["job_type"], color_mode),
    )
    if not saved:
        raise HTTPException(409, "Este pedido já foi para o pagamento e não pode mais ser alterado.")
    return public_job_view(db.get_job(job_id))  # type: ignore


def _preflight(job: Dict[str, Any], print_pdf, settings: Dict[str, str]) -> None:
    """Antes de cobrar: o arquivo imprime mesmo? Alguma folha é praticamente toda preta?"""
    try:
        coverage = preflight_pdf(print_pdf)
    except Exception as exc:
        print_pdf.unlink(missing_ok=True)
        logger.warning("job=%s recusado no preflight: %s", job["id"], exc)
        raise HTTPException(400, "Este arquivo não pode ser impresso. Salve em PDF novamente ou envie como foto.")
    limit = _setting_number(settings, "max_ink_coverage_pct")
    if coverage and limit > 0 and max(coverage) > limit:
        print_pdf.unlink(missing_ok=True)
        page = pdf_tools.parse_page_range(job["page_range"], int(job["orig_pages"]))[coverage.index(max(coverage))] + 1
        logger.info("job=%s recusado: página %d com %.0f%% de toner", job["id"], page, max(coverage))
        raise HTTPException(
            400, f"A página {page} é quase toda escura e gasta toner demais. Use fundo claro ou retire essa página."
        )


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
            return public_job_view(job)

        if job["status"] != "DRAFT":
            raise HTTPException(409, f"Este pedido não pode gerar Pix (status atual: {job['status']}).")

        if is_maintenance_active(s):
            raise HTTPException(503, "Totem em manutenção, voltamos em instantes.")

        if job["job_type"] != "SCAN_PDF":
            if live_state["printing_busy"] or print_lock.locked():
                raise HTTPException(503, "Máquina imprimindo outro pedido. Tente em alguns segundos.")
            _check_order_size(int(job["total_billable_pages"]), s)
            if retained_jobs():
                raise HTTPException(503, HELD_MESSAGE)
            snap = _refresh_snapshot()
            if not snap.can_accept_job:
                raise HTTPException(503, public_block_reason(snap))
            sheets = int(job["selected_pages"])
            sheets = ((sheets + 1) // 2 if job["duplex"] else sheets) * int(job["copies"])
            if snap.paper_sheets is not None and snap.paper_sheets < sheets:
                raise HTTPException(
                    409, f"Há papel para cerca de {snap.paper_sheets} folhas. Reduza o pedido ou avise o responsável."
                )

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
            logger.error("job=%s falha ao preparar páginas: %s", job_id, exc)
            raise HTTPException(400, "Não foi possível preparar as páginas. Envie o arquivo novamente.")
        if job["job_type"] != "SCAN_PDF":
            _preflight(job, print_pdf, s)

        base_url = get_effective_base_url(s)
        webhook_url = f"{base_url}/api/webhooks/mercadopago" if base_url.startswith("https://") else None

        try:
            gw = resolve_runtime("get_pix_gateway", get_pix_gateway)(s)
            charge = gw.create_charge(
                job_id=job_id,
                amount=float(job["amount"]),
                description=f"{job['job_type']} {job['total_billable_pages']} pag - {s['machine_name']}",
                webhook_url=webhook_url,
                expire_minutes=int(s.get("pix_expire_minutes", "10") or 10),
            )
        except Exception as exc:
            print_pdf.unlink(missing_ok=True)
            logger.error("job=%s falha ao gerar cobrança Pix: %s", job_id, exc)
            alerts.send_alert(
                "pix_create_error",
                "🚨 Falha ao gerar cobrança Pix",
                f"Pedido #{job_id}: {exc}",
                cooldown_seconds=900,
            )
            raise HTTPException(502, "Não foi possível gerar o Pix agora. Tente novamente em instantes.")

        # Regrava exatamente o que foi cobrado: um /configure enviado enquanto o banco respondia
        # não pode trocar 1 cópia paga por 50 impressas.
        charged = {
            k: job[k]
            for k in ("page_range", "selected_pages", "copies", "duplex", "color_mode", "total_billable_pages", "amount")
        }
        db.update_job(
            job_id,
            status="AWAITING_PAYMENT",
            pix_txid=charge.txid,
            pix_code=charge.copia_e_cola,
            pix_mode=charge.mode,
            **charged,
        )
        orig_pdf.unlink(missing_ok=True)
        return public_job_view(db.get_job(job_id))  # type: ignore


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

    if job["status"] == "AWAITING_PAYMENT" and check_payment(job, "consulta do cliente", 2.5) == "approved":
        job = db.get_job(job_id) or job
    return public_job_view(job)
