from typing import Any, Dict, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

import database as db
from logger import get_logger
from routers.public import public_job_view
from services.pix_reconcile import check_payment
from services.print_worker import _trigger_print_if_unclaimed
from services.state import require_admin

router = APIRouter()
logger = get_logger(__name__)


@router.post("/api/jobs/{job_id}/pay-mock")
def pay_mock(
    job_id: str,
    request: Request,
    x_admin_pin: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    """Pagamento simulado: exige o PIN técnico, senão quem tiver o link imprime de graça."""
    if db.get_setting("pix_mode", "MOCK").upper() != "MOCK":
        raise HTTPException(403, "Simulação bloqueada: gateway em modo real.")
    require_admin(x_admin_pin, request=request)
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "Pedido não encontrado.")
    if (job.get("pix_mode") or "MOCK").upper() != "MOCK":
        raise HTTPException(403, "Este pedido tem uma cobrança Pix real em aberto.")
    _trigger_print_if_unclaimed(job_id, "Pagamento Pix simulado confirmado.")
    logger.info("job=%s pagamento MOCK confirmado", job_id)
    return public_job_view(db.get_job(job_id))  # type: ignore


def _confirm_by_txid(txid: str, origin: str) -> None:
    """O aviso do banco é só um gatilho: quem confirma é a consulta autenticada ao gateway."""
    job = db.get_job_by_txid(txid) if txid else None
    if job and job["status"] in ("AWAITING_PAYMENT", "EXPIRED"):
        check_payment(job, origin)


async def _json_body(request: Request) -> Dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


@router.post("/api/webhooks/mercadopago")
async def mercadopago_webhook(request: Request) -> Dict[str, str]:
    txid = request.query_params.get("data.id") or request.query_params.get("id") or ""
    if not txid:
        body = await _json_body(request)
        data = body.get("data")
        txid = str((data.get("id") if isinstance(data, dict) else "") or body.get("id") or "")
    await run_in_threadpool(_confirm_by_txid, txid, "webhook Mercado Pago")
    return {"status": "ok"}


@router.post("/api/webhooks/inter")
@router.post("/api/webhooks/inter/pix")  # o padrão Pix do Bacen acrescenta /pix à URL cadastrada
async def inter_webhook(request: Request) -> Dict[str, str]:
    items = (await _json_body(request)).get("pix")
    for item in (items if isinstance(items, list) else [])[:50]:
        if isinstance(item, dict):
            await run_in_threadpool(_confirm_by_txid, str(item.get("txid") or ""), "webhook Inter PJ")
    return {"status": "ok"}
