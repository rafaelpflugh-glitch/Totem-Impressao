import math
import threading
from typing import Any, Dict

import alerts
import database as db
from logger import get_logger
from pix_gateway import get_pix_gateway, refund_with_retry
from printer_io import print_pdf_and_audit
from services.maintenance import cleanup_job_files
from services.state import get_tmp_dir, live_state, resolve_runtime

logger = get_logger(__name__)
print_lock = threading.Lock()
pix_create_lock = threading.Lock()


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


def _handle_late_expired_payment(job: Dict[str, Any], e2e_id: str = "") -> None:
    """Se um pagamento Pix chegar após o pedido expirar, estorna automaticamente uma única vez."""
    job_id = job["id"]
    if not db.claim_late_payment_refund(
        job_id,
        "Pix recebido após expiração — iniciando estorno.",
        e2e_id=e2e_id,
    ):
        return

    def _refund_worker() -> None:
        s = db.get_settings()
        gw = resolve_runtime("get_pix_gateway", get_pix_gateway)(s)
        ref_fn = resolve_runtime("refund_with_retry", refund_with_retry)
        res = ref_fn(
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
        logger.warning("job=%s pix expirado -> estorno=%s (%s)", job_id, res.success, res.message)
        alerts.send_alert(
            f"late_refund_{job_id}",
            "⏱️ Pix pago após expiração (estornado)"
            if res.success
            else "🚨 Falha ao estornar Pix expirado",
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
    from services.watchdog import _refresh_snapshot

    job = db.get_job(job_id)
    if not job:
        return

    tmp_dir = get_tmp_dir()
    gw_fn = resolve_runtime("get_pix_gateway", get_pix_gateway)
    ref_fn = resolve_runtime("refund_with_retry", refund_with_retry)

    if job["job_type"] == "SCAN_PDF":
        pdf_file = tmp_dir / f"{job_id}_print.pdf"
        if pdf_file.exists():
            db.update_job(
                job_id,
                status="COMPLETED",
                message="Digitalização concluída! PDF liberado para download.",
            )
        else:
            s = db.get_settings()
            gw = gw_fn(s)
            refund = ref_fn(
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
            print_pdf = tmp_dir / f"{job_id}_print.pdf"
            if not print_pdf.exists():
                gw = gw_fn(s)
                refund = ref_fn(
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
            logger.info(
                "job=%s iniciando impressão type=%s pages=%s copies=%s duplex=%s color=%s",
                job_id, job["job_type"], job["selected_pages"], job["copies"], bool(job["duplex"]), job.get("color_mode", "bw"),
            )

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
                logger.info("job=%s concluído delta=%s (%s -> %s)", job_id, res.actual_delta, res.count_before, res.count_after)
                db.update_job(
                    job_id,
                    status="COMPLETED",
                    count_before=res.count_before,
                    count_after=res.count_after,
                    actual_delta=res.actual_delta,
                    message=res.message,
                )
            elif res.status == "PENDING_AUDIT":
                logger.warning("job=%s marcado PENDING_AUDIT: %s", job_id, res.message)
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
                    gw = gw_fn(s)
                    refund = ref_fn(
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
                        logger.error("job=%s REFUND_ERROR valor=%.2f: %s", job_id, refund_amt, refund.message)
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
