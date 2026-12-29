import sys
import threading
import webbrowser
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

import database as db
from instance_lock import AlreadyRunning, acquire_instance_lock
from logger import get_logger
from middleware import BodyLimitMiddleware, SecurityHeadersMiddleware
from pix_gateway import get_pix_gateway, refund_with_retry
from routers import admin as admin_router
from routers import public as public_router
from routers import webhooks as webhooks_router
from routers.admin import (
    MaintenanceReq,
    ResolveAuditReq,
    PinLoginReq,
    ProbePrinterReq,
    admin_dashboard,
    admin_export_csv,
    admin_get_settings,
    admin_login,
    admin_maintenance,
    admin_print_test_page,
    admin_probe_printer,
    admin_qr_poster,
    admin_resolve_audit,
    admin_retry_refund,
    admin_save_settings,
    admin_test_telegram,
    generate_qr_poster_pdf,
    generate_test_page_pdf,
    partner_dashboard,
    partner_export_csv,
    partner_login,
)
from routers.public import (
    ConfigureReq,
    ScanReq,
    client_manifest,
    configure_job,
    create_pix_for_job,
    download_scanned_pdf,
    health_check,
    job_status,
    manifest,
    partner_manifest,
    public_status,
    pwa_share_target,
    scan_document,
    service_worker,
    upload_file,
    upload_id,
)
from routers.webhooks import inter_webhook, mercadopago_webhook, pay_mock
from services import state as st
from services.maintenance import _cleanup_expired_files, cleanup_job_files, run_startup_recovery
from services.pix_reconcile import reconcile_loop, reconcile_once
from services.print_worker import (
    _execute_print_job,
    _handle_late_expired_payment,
    _trigger_print_if_unclaimed,
    calc_proportional_refund,
    pix_create_lock,
    print_lock,
)
from services.state import (
    BASE_DIR,
    PORT,
    TMP_DIR,
    _build_low_supply_alerts,
    _render_pwa_icon_png,
    build_qr_svg,
    calc_price,
    get_effective_base_url,
    get_lan_ip,
    is_maintenance_active,
    live_state,
    require_admin,
    require_partner,
    scan_lock,
)
from services.watchdog import (
    _maybe_send_keep_awake,
    _refresh_snapshot,
    _send_preventive_supply_alerts,
    build_daily_summary_text,
    maybe_send_daily_summary,
    snmp_watchdog_loop,
)
from tunnel_manager import QuickTunnelManager


logger = get_logger("app")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Antes da recuperação: uma 2ª cópia aberta por engano mexeria nos pedidos em andamento
    instance_lock = acquire_instance_lock()
    run_startup_recovery()
    logger.info("PrintFácil iniciado (lifespan startup OK).")
    threading.Thread(target=snmp_watchdog_loop, daemon=True).start()
    threading.Thread(target=reconcile_loop, daemon=True).start()

    if not db.get_setting("public_base_url", "").strip():
        st.tunnel_mgr = QuickTunnelManager(
            local_port=PORT,
            on_url=lambda u: live_state.__setitem__("tunnel_url", u),
        )
        st.tunnel_mgr.start()
    try:
        yield
    finally:
        if st.tunnel_mgr:
            st.tunnel_mgr.stop()
        instance_lock.close()


# Sem /docs e /openapi.json: não há por que publicar o mapa das rotas de /admin
app = FastAPI(title="PrintFácil", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(BodyLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)

if (BASE_DIR / "static").is_dir():
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

app.include_router(public_router.router)
app.include_router(admin_router.router)
app.include_router(webhooks_router.router)


if __name__ == "__main__":
    url = f"http://127.0.0.1:{PORT}/admin"
    logger.info("PrintFácil iniciando...")
    logger.info("Painel Técnico  : %s", url)
    logger.info("Portal da Loja  : http://127.0.0.1:%s/parceiro", PORT)
    try:
        acquire_instance_lock().close()
    except AlreadyRunning as exc:
        logger.error("%s", exc)
        sys.exit(3)
    if "--sem-navegador" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")
