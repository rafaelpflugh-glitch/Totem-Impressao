import math
import os
import threading
from typing import Any, Dict

import alerts
import database as db
from logger import get_logger
from pix_gateway import PixRefund, get_pix_gateway, refund_with_retry, settings_for_job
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


def expected_counter_delta(job: Dict[str, Any], settings: Dict[str, str]) -> int:
    """Quanto o contador da impressora deve subir para este pedido (por face ou por folha)."""
    pages = max(1, int(job.get("selected_pages") or 1))
    if job.get("duplex") and settings.get("duplex_counter_mode") == "per_sheet":
        pages = math.ceil(pages / 2)
    return pages * max(1, int(job.get("copies") or 1))


def refund_job(job: Dict[str, Any], amount: float, reason: str, note: str, **fields: Any) -> PixRefund:
    """Estorna pelo gateway que cobrou, grava o resultado e alerta se falhar."""
    job_id = job["id"]
    amount = round(float(amount), 2)
    # Gravado antes: se o processo cair no meio, o reenvio usa exatamente o mesmo valor
    db.update_job(job_id, refund_amount=amount)
    try:
        gw = resolve_runtime("get_pix_gateway", get_pix_gateway)(settings_for_job(db.get_settings(), job))
        refund = resolve_runtime("refund_with_retry", refund_with_retry)(
            gw,
            txid=job.get("pix_txid") or job_id,
            e2e_id=job.get("pix_e2e_id") or "",
            amount=amount,
            reason=reason,
        )
    except Exception as exc:
        refund = PixRefund(success=False, message=f"Estorno não executado: {exc}")

    db.update_job(
        job_id,
        status="REFUNDED" if refund.success else "REFUND_ERROR",
        message=f"{note} | {refund.message}",
        **fields,
    )
    if refund.success:
        logger.info("job=%s estorno R$ %.2f OK (%s)", job_id, amount, reason)
    else:
        logger.error("job=%s REFUND_ERROR valor=%.2f: %s", job_id, amount, refund.message)
        alerts.send_alert(
            f"refund_error_{job_id}",
            "🚨 REFUND_ERROR (estorno Pix falhou)",
            f"Pedido #{job_id} — R$ {amount:.2f} | {refund.message}",
            force=True,
        )
    return refund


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
        fresh = db.get_job(job_id) or job
        res = refund_job(fresh, float(fresh["amount"]), "LATE_PAYMENT_REFUND", "Pix pago após expiração")
        if res.success:
            alerts.send_alert(
                f"late_refund_{job_id}",
                "⏱️ Pix pago após expiração (estornado)",
                f"Pedido #{job_id} — R$ {float(fresh['amount']):.2f} — {res.message}",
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
    """Executa o pedido pago. Erro inesperado nunca deixa o cliente preso em "Imprimindo"."""
    try:
        _run_paid_job(job_id)
    except Exception as exc:
        logger.exception("job=%s erro inesperado na execução", job_id)
        for status in ("PAID", "PRINTING"):
            if db.update_job_if_status(
                job_id, status, status="PENDING_AUDIT", message=f"Erro interno na execução: {exc}"
            ):
                alerts.send_alert(
                    f"pending_audit_{job_id}",
                    "🚨 PENDING_AUDIT (erro interno)",
                    f"Pedido #{job_id} foi pago e não concluiu. Resolva em /admin > Histórico.",
                    force=True,
                )


def _run_paid_job(job_id: str) -> None:
    from services.watchdog import _refresh_snapshot

    job = db.get_job(job_id)
    if not job:
        return

    tmp_dir = get_tmp_dir()

    if job["job_type"] == "SCAN_PDF":
        pdf_file = tmp_dir / f"{job_id}_print.pdf"
        if pdf_file.exists():
            os.utime(pdf_file)  # os 15 min para baixar contam a partir do pagamento
            db.update_job(
                job_id,
                status="COMPLETED",
                message="Digitalização concluída! PDF liberado para download.",
            )
        else:
            refund_job(job, float(job["amount"]), "MISSING_SCAN_PDF", "PDF digitalizado expirou antes do pagamento")
        return

    with print_lock:
        live_state["printing_busy"] = True
        try:
            s = db.get_settings()
            print_pdf = tmp_dir / f"{job_id}_print.pdf"
            if not print_pdf.exists():
                refund_job(job, float(job["amount"]), "MISSING_FILE", "Arquivo ausente antes da impressão")
                return

            db.update_job(job_id, status="PRINTING", message="Enviando para a impressora...")
            logger.info(
                "job=%s iniciando impressão type=%s pages=%s copies=%s duplex=%s color=%s",
                job_id, job["job_type"], job["selected_pages"], job["copies"], bool(job["duplex"]), job.get("color_mode", "bw"),
            )

            selected_pages = int(job["selected_pages"])
            copies = int(job["copies"])
            duplex = bool(job["duplex"])
            expected_total = expected_counter_delta(job, s)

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
                # Páginas (faces) por cópia; a conversão para folhas é feita só no print_pdf_and_audit
                expected_pages=selected_pages,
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
                    partial_note = (
                        f" [Estorno proporcional: R$ {refund_amt:.2f}]"
                        if refund_amt < float(job["amount"])
                        else ""
                    )
                    refund = refund_job(
                        job,
                        refund_amt,
                        res.status,
                        f"{res.message}{partial_note}",
                        count_before=res.count_before,
                        count_after=res.count_after,
                        actual_delta=res.actual_delta,
                    )
                    if refund.success and "retido na fila" in (res.message or "").lower():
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
