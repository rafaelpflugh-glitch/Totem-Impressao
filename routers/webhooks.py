from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Request

import database as db
from logger import get_logger
from pix_gateway import get_pix_gateway
from services.print_worker import _trigger_print_if_unclaimed
from services.state import resolve_runtime

router = APIRouter()
logger = get_logger(__name__)


@router.post("/api/jobs/{job_id}/pay-mock")
def pay_mock(job_id: str) -> Dict[str, Any]:
    s = db.get_settings()
    if s.get("pix_mode", "MOCK").upper() != "MOCK":
        raise HTTPException(403, "Simulação bloqueada: gateway em modo real.")
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "Pedido não encontrado.")
    _trigger_print_if_unclaimed(job_id, "Pagamento Pix simulado confirmado.")
    logger.info("job=%s pagamento MOCK confirmado", job_id)
    return db.get_job(job_id)  # type: ignore


@router.post("/api/webhooks/mercadopago")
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
                    gw = resolve_runtime("get_pix_gateway", get_pix_gateway)(s)
                    st = gw.check_status(txid)
                    if st.state == "approved":
                        logger.info("job=%s webhook MP aprovado txid=%s", job["id"], txid)
                        _trigger_print_if_unclaimed(
                            job["id"], "Pix aprovado (Webhook MP).", e2e_id=st.e2e_id
                        )
                except Exception as exc:
                    logger.error("job=%s erro no webhook MP: %s", job["id"], exc)
    return {"status": "ok"}


@router.post("/api/webhooks/inter")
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
                    gw = resolve_runtime("get_pix_gateway", get_pix_gateway)(s)
                    st = gw.check_status(txid)
                    if st.state == "approved":
                        _trigger_print_if_unclaimed(
                            job["id"],
                            "Pix aprovado (Webhook Inter PJ).",
                            e2e_id=st.e2e_id or e2e,
                        )
    except Exception:
        pass
    return {"status": "ok"}
