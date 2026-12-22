import csv
import io
import uuid
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from PIL import Image, ImageDraw
from pydantic import BaseModel

import alerts
import database as db
import screen_designer
import security
import ui
from logger import get_logger
from pix_gateway import get_pix_gateway, refund_with_retry
from printer_io import print_pdf_and_audit
from services import state as st
from services.print_worker import calc_proportional_refund, print_lock
from services.state import (
    _build_low_supply_alerts,
    _load_font,
    build_qr_svg,
    get_effective_base_url,
    get_tmp_dir,
    is_maintenance_active,
    live_state,
    require_admin,
    require_partner,
    resolve_runtime,
)
from services.watchdog import _refresh_snapshot
from snmp_monitor import PrinterSnapshot, read_printer_snapshot

router = APIRouter()
logger = get_logger(__name__)


class PinLoginReq(BaseModel):
    pin: str


class ProbePrinterReq(BaseModel):
    ip: str
    community: str = "public"


class MaintenanceReq(BaseModel):
    enable: bool
    reason: str = "MANUTENCAO"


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

    y += 210
    draw.line([(110, y), (w - 110, y)], fill=ink, width=2)
    draw.text(
        (110, y + 25),
        "Impressao contabilizada automaticamente como PAGINA_TESTE (sem cobranca).",
        fill=muted_ink,
        font=f_body,
    )

    img.save(str(dst_path), "PDF", resolution=150.0)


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


# --- Páginas Admin & Parceiro ---
@router.get("/admin", response_class=HTMLResponse)
def admin_page() -> str:
    return ui.render_admin_html()


@router.get("/parceiro", response_class=HTMLResponse)
def partner_page() -> str:
    return ui.render_partner_html()


# --- Rotas API Admin (Técnico) ---
@router.post("/api/admin/login")
def admin_login(req: PinLoginReq, request: Request) -> Dict[str, bool]:
    require_admin(req.pin.strip(), request=request)
    return {"ok": True}


@router.get("/api/admin/settings")
def admin_get_settings(
    request: Request,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, str]:
    require_admin(x_admin_pin, request=request)
    return db.get_settings()


@router.post("/api/admin/settings")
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


@router.post("/api/admin/test-telegram")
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


@router.post("/api/admin/probe-printer")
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


@router.post("/api/admin/test-page")
def admin_print_test_page(
    request: Request,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """Dispara 1 página de diagnóstico A4 contabilizada como manutenção técnica."""
    require_admin(x_admin_pin, request=request)
    if not print_lock.acquire(blocking=False):
        raise HTTPException(409, "Impressora ocupada no momento. Aguarde concluir o pedido atual.")

    tmp_pdf = get_tmp_dir() / f"testpage_{uuid.uuid4().hex[:8]}.pdf"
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


@router.get("/api/admin/export-csv")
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


@router.post("/api/admin/jobs/{job_id}/retry-refund")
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
        raise HTTPException(
            409,
            f"Reenvio de estorno permitido apenas para REFUND_ERROR (atual: {job['status']}).",
        )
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
    gw = resolve_runtime("get_pix_gateway", get_pix_gateway)(s)
    ref_fn = resolve_runtime("refund_with_retry", refund_with_retry)
    res = ref_fn(
        gw,
        txid=job.get("pix_txid") or job_id,
        e2e_id=job.get("pix_e2e_id") or "",
        amount=refund_amt,
        reason="ADMIN_RETRY",
    )
    if res.success:
        logger.info("job=%s estorno manual reenviado com sucesso (R$ %.2f)", job_id, refund_amt)
        db.update_job(job_id, status="REFUNDED", message=f"[Reenvio R$ {refund_amt:.2f}] {res.message}")
    else:
        logger.error("job=%s falha no reenvio manual de estorno: %s", job_id, res.message)
    return {"ok": res.success, "message": res.message}


@router.post("/api/admin/maintenance")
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


@router.get("/api/admin/dashboard")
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
        "tunnel_status": st.tunnel_mgr.status if st.tunnel_mgr else "URL manual",
        "snapshot": asdict(snap),
        "low_supply_alerts": _build_low_supply_alerts(snap),
        "active_maintenance": db.get_active_maintenance(),
        "client_url": client_url,
        "partner_url": partner_url,
        "qr_svg": build_qr_svg(client_url, px=190),
        "report": db.get_financial_report(period=period),
    }


# --- Rotas Portal do Parceiro (Empresa / Tabacaria / Condomínio) ---
@router.post("/api/partner/login")
def partner_login(req: PinLoginReq, request: Request) -> Dict[str, bool]:
    require_partner(req.pin.strip(), request=request)
    return {"ok": True}


@router.get("/api/partner/dashboard")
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


# --- Rotas Editor do Visor (/visor e /api/visor/*) ---
router.include_router(
    screen_designer.create_router(
        lambda: f"{get_effective_base_url(db.get_settings())}/p/{db.get_setting('machine_id', 'tabacaria_01')}"
    )
)
