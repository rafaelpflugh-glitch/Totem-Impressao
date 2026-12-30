"""Regressões de dinheiro, concorrência e segurança. Não usa impressora, banco real nem internet."""
import io
import socket
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter

import alerts
import app as totem_app
import database as db
import pix_gateway
import printer_io
import security
import snmp_monitor as sm
import supervisor
from routers import admin as admin_mod
from services import autonomy, maintenance, pix_reconcile, retained, state
from snmp_monitor import PrinterSnapshot, read_printer_snapshot


def pdf_bytes(pages: int = 1) -> bytes:
    w, buf = PdfWriter(), io.BytesIO()
    for _ in range(pages):
        w.add_blank_page(width=595, height=842)
    w.write(buf)
    return buf.getvalue()


def snap(count: int = 100, status: str = "idle", **kw) -> PrinterSnapshot:
    return PrinterSnapshot(online=True, status=status, life_count=count, can_accept_job=True, **kw)


class FakeGateway:
    def __init__(self, state="pending", refund_ok=True):
        self.state, self.refund_ok, self.refunds, self.on_charge = state, refund_ok, [], None

    def create_charge(self, job_id, amount, **_kw):
        if self.on_charge:
            self.on_charge()
        return pix_gateway.PixCharge(txid=f"TX{job_id}", copia_e_cola="000201PIX", mode="MERCADO_PAGO")

    def check_status(self, txid):
        return pix_gateway.PixStatus(state=self.state, e2e_id="E2E1")

    def refund(self, txid, e2e_id, amount, reason):
        self.refunds.append(amount)
        return pix_gateway.PixRefund(success=self.refund_ok, message="detalhe interno do gateway")


class Base(unittest.TestCase):
    """Banco e pasta temporários; nenhum teste toca em totem.db."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name)
        self.gw = FakeGateway()
        for p in (
            patch.object(db, "DB_PATH", self.tmp / "t.db"),
            patch.object(totem_app, "TMP_DIR", self.tmp),
            patch.object(totem_app, "get_pix_gateway", lambda _s: self.gw),
            patch("services.watchdog.read_printer_snapshot", lambda **_k: snap()),
            patch("pix_gateway.time.sleep"),
            patch.dict(state.live_state, {"snapshot": snap(), "printing_busy": False}),
        ):
            p.start()
            self.addCleanup(p.stop)
        # Última limpeza registrada = primeira a rodar: espera estornos/impressões em segundo plano
        before = set(threading.enumerate())
        self.addCleanup(lambda: [t.join(5) for t in set(threading.enumerate()) - before])
        db.init_db()
        security.pin_guard.reset()
        security.rate_limiter.reset()
        state._last_pix_check.clear()
        pix_reconcile._closed_at_bank.clear()
        retained._idle_since.clear()
        retained._reset_tried.clear()
        self.http = TestClient(totem_app.app)  # sem "with": não inicia watchdog nem túnel
        self.admin = {"X-Admin-Pin": "1234"}

    def job(self, jid="j1", status="AWAITING_PAYMENT", age_min=0, **kw):
        base = dict(
            id=jid, machine_id="m", filename="a.pdf", job_type="PDF", orig_pages=5, page_range="",
            selected_pages=5, copies=1, duplex=False, color_mode="bw", total_billable_pages=5,
            amount=10.0, status=status,
        )
        extra = {k: kw.pop(k) for k in list(kw) if k not in base}
        db.create_job({**base, **kw})
        db.update_job(jid, **{"pix_txid": f"TX{jid}", "pix_mode": "MERCADO_PAGO", **extra})
        ts = (datetime.now() - timedelta(minutes=age_min)).strftime("%Y-%m-%d %H:%M:%S")
        with db.get_conn() as c:
            c.execute("UPDATE jobs SET updated_at = ? WHERE id = ?", (ts, jid))
        return db.get_job(jid)

    def age(self, jid, minutes, *cols):
        ts = (datetime.now() - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
        with db.get_conn() as c:
            for col in cols or ("updated_at",):
                c.execute(f"UPDATE jobs SET {col} = ? WHERE id = ?", (ts, jid))

    def wait(self, jid, *statuses):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            if db.get_job(jid)["status"] in statuses:
                return db.get_job(jid)
            threading.Event().wait(0.02)
        self.fail(f"{jid} ficou em {db.get_job(jid)['status']}, esperado {statuses}")


class TestGateway(unittest.TestCase):
    def test_mp_sends_partial_amount(self):
        resp = MagicMock(status_code=201)
        resp.json.return_value = {"status": "approved"}
        listed = MagicMock(status_code=200)
        listed.json.return_value = []
        with patch.object(pix_gateway.requests, "get", return_value=listed), \
             patch.object(pix_gateway.requests, "post", return_value=resp) as post:
            out = pix_gateway.MercadoPagoPixGateway("t").refund("9", "", 4.0, "x")
        self.assertTrue(out.success)
        self.assertEqual(post.call_args.kwargs["json"], {"amount": 4.0})

    def test_mp_rejected_refund_is_failure(self):
        resp = MagicMock(status_code=201)
        resp.json.return_value = {"status": "rejected"}
        with patch.object(pix_gateway.requests, "get", return_value=MagicMock(status_code=500)), \
             patch.object(pix_gateway.requests, "post", return_value=resp):
            self.assertFalse(pix_gateway.MercadoPagoPixGateway("t").refund("9", "", 4.0, "x").success)

    def test_mp_never_refunds_twice(self):
        listed = MagicMock(status_code=200)
        listed.json.return_value = [{"amount": 4.0, "status": "approved"}]
        with patch.object(pix_gateway.requests, "get", return_value=listed), \
             patch.object(pix_gateway.requests, "post") as post:
            self.assertTrue(pix_gateway.MercadoPagoPixGateway("t").refund("9", "", 4.0, "x").success)
        post.assert_not_called()

    def test_inter_moves_past_a_refused_refund_id(self):
        gw = pix_gateway.InterPJPixGateway.__new__(pix_gateway.InterPJPixGateway)
        gw.cert_file = gw.key_file = Path("x")
        refused, missing, created = MagicMock(status_code=200), MagicMock(status_code=404), MagicMock(status_code=201)
        refused.json.return_value = {"status": "NAO_REALIZADO"}
        created.json.return_value = {"status": "EM_PROCESSAMENTO"}
        with patch.object(gw, "_headers", return_value={}), \
             patch.object(pix_gateway.requests, "get", side_effect=[refused, missing]), \
             patch.object(pix_gateway.requests, "put", return_value=created) as put:
            self.assertTrue(gw.refund("TX", "E2E", 4.0, "x").success)
        self.assertIn("/devolucao/DV2TX", put.call_args.args[0])

    def test_mp_charge_expires_soon_and_respects_minimum(self):
        resp = MagicMock(status_code=201)
        resp.json.return_value = {"id": 1, "point_of_interaction": {"transaction_data": {"qr_code": "x"}}}
        with patch.object(pix_gateway.requests, "post", return_value=resp) as post:
            pix_gateway.MercadoPagoPixGateway("t").create_charge("j", 1.5, "d", expire_minutes=10)
        exp = datetime.fromisoformat(post.call_args.kwargs["json"]["date_of_expiration"])
        minutes = (exp - datetime.now(exp.tzinfo)).total_seconds() / 60
        self.assertTrue(30 < minutes < 32, minutes)


class TestMoney(Base):
    def test_configure_during_charge_cannot_change_what_was_paid(self):
        jid = self.http.post("/api/jobs/upload", files={"file": ("a.pdf", pdf_bytes(), "application/pdf")}).json()["id"]
        # No meio da criação da cobrança, o cliente tenta trocar para 50 cópias
        self.gw.on_charge = lambda: totem_app.configure_job(jid, totem_app.ConfigureReq(copies=50))
        r = self.http.post(f"/api/jobs/{jid}/pix")
        self.assertEqual(r.status_code, 200, r.text)
        j = db.get_job(jid)
        self.assertEqual((j["copies"], j["amount"], j["total_billable_pages"]), (1, 1.5, 1))
        self.assertEqual(self.http.post(f"/api/jobs/{jid}/configure", json={"copies": 50}).status_code, 404)

    def test_paid_at_last_minute_prints_instead_of_expiring(self):
        self.job(age_min=11)
        self.gw.state = "approved"
        with patch("services.print_worker._execute_print_job") as run:
            pix_reconcile.reconcile_once()
            time.sleep(0.05)
        run.assert_called_once_with("j1")
        self.assertEqual(db.get_job("j1")["status"], "PAID")

    def test_late_payment_is_found_without_webhook_and_refunded_once(self):
        self.job(age_min=11)
        pix_reconcile.reconcile_once()
        self.assertEqual(db.get_job("j1")["status"], "EXPIRED")
        self.gw.state = "approved"
        for _ in range(3):
            state._last_pix_check.clear()
            pix_reconcile.reconcile_once()
        self.wait("j1", "REFUNDED")
        self.assertEqual(self.gw.refunds, [10.0])

    def test_mock_jobs_expire_without_calling_bank(self):
        self.job(age_min=11, pix_txid="MOCKX", pix_mode="MOCK")
        with patch.object(self.gw, "check_status", side_effect=AssertionError("consultou o banco")):
            pix_reconcile.reconcile_once()
        self.assertEqual(db.get_job("j1")["status"], "EXPIRED")

    def test_partial_refund_flow_and_report(self):
        self.job(status="PAID")
        (self.tmp / "j1_print.pdf").write_bytes(pdf_bytes(5))
        res = printer_io.PrintAuditResult("COUNTER_MISMATCH", "faltou", 100, 103, 3)
        with patch("services.print_worker.print_pdf_and_audit", return_value=res):
            totem_app._execute_print_job("j1")
        self.assertEqual(self.gw.refunds, [4.0])
        rep = db.get_financial_report("today")["summary"]
        self.assertEqual((rep["gross_revenue"], rep["refunded_amount"], rep["billed_pages"]), (6.0, 4.0, 3))
        row = self.http.get("/api/partner/dashboard", headers={"X-Partner-Pin": "0000"}).json()["recent_jobs"][0]
        self.assertEqual((row["amount"], row["pages"], row["status"]), (6.0, 3, "Estorno parcial"))
        pub = self.http.get("/api/jobs/j1").json()
        self.assertIn("R$ 4,00", pub["message"])
        self.assertNotIn("gateway", pub["message"])

    def test_retry_uses_same_amount_and_original_gateway(self):
        self.job(status="REFUND_ERROR", refund_amount=4.0)
        seen = []
        with patch.object(totem_app, "get_pix_gateway", lambda s: seen.append(s["pix_mode"]) or self.gw):
            r = self.http.post("/api/admin/jobs/j1/retry-refund", headers=self.admin)
        self.assertTrue(r.json()["ok"])
        self.assertEqual((self.gw.refunds, seen), ([4.0], ["MERCADO_PAGO"]))  # painel está em MOCK

    def test_pending_audit_can_be_closed(self):
        self.job("a", "PENDING_AUDIT")
        self.job("b", "PENDING_AUDIT")
        url = "/api/admin/jobs/{}/resolve-audit"
        self.assertEqual(self.http.post(url.format("a"), json={"action": "refund"}).status_code, 401)
        self.http.post(url.format("a"), json={"action": "refund"}, headers=self.admin)
        self.http.post(url.format("b"), json={"action": "delivered"}, headers=self.admin)
        self.assertEqual((db.get_job("a")["status"], db.get_job("b")["status"]), ("REFUNDED", "COMPLETED"))
        self.assertEqual(self.gw.refunds, [10.0])
        again = self.http.post(url.format("a"), json={"action": "refund"}, headers=self.admin)
        self.assertEqual(again.status_code, 409)

    def test_unexpected_error_before_sending_refunds(self):
        self.job(status="PAID")
        (self.tmp / "j1_print.pdf").write_bytes(pdf_bytes())
        with patch("services.print_worker.print_pdf_and_audit", side_effect=KeyError("boom")):
            totem_app._execute_print_job("j1")
        self.assertEqual((db.get_job("j1")["status"], self.gw.refunds), ("REFUNDED", [10.0]))
        self.assertFalse(state.live_state["printing_busy"])

    def test_restart_during_late_refund_returns_to_queue(self):
        self.job(status="LATE_PAYMENT_REFUND")
        db.recover_stuck_jobs()
        self.assertEqual(db.get_job("j1")["status"], "REFUND_ERROR")

    def test_mock_revenue_leaves_report_when_going_live(self):
        self.job("m", "COMPLETED", pix_mode="MOCK")
        self.job("r", "COMPLETED")
        self.assertEqual(db.get_financial_report("today")["summary"]["gross_revenue"], 20.0)
        db.update_settings({"pix_mode": "MERCADO_PAGO"})
        self.assertEqual(db.get_financial_report("today")["summary"]["gross_revenue"], 10.0)

    def test_pay_mock_needs_admin_pin(self):
        self.job(pix_txid="MOCKX", pix_mode="MOCK")
        self.assertEqual(self.http.post("/api/jobs/j1/pay-mock").status_code, 401)
        self.assertEqual(db.get_job("j1")["status"], "AWAITING_PAYMENT")

    def test_pay_mock_refuses_real_charge(self):
        self.job()
        self.assertEqual(self.http.post("/api/jobs/j1/pay-mock", headers=self.admin).status_code, 403)
        self.assertEqual(db.get_job("j1")["status"], "AWAITING_PAYMENT")

    def test_old_database_is_migrated(self):
        with db.get_conn() as c:
            c.execute("ALTER TABLE jobs DROP COLUMN pix_mode")
            c.execute("ALTER TABLE jobs DROP COLUMN refund_amount")
            c.execute(
                "INSERT INTO jobs (id, machine_id, created_at, updated_at, filename, job_type, orig_pages, page_range,"
                " selected_pages, copies, duplex, total_billable_pages, amount, status, pix_txid)"
                " VALUES ('old','m','x','x','f','PDF',1,'',1,1,0,1,1.5,'COMPLETED','MOCKOLD')"
            )
        db.init_db()
        self.assertEqual(db.get_job("old")["pix_mode"], "MOCK")


class TestAbuse(Base):
    """Golpes físicos e de volume."""

    def hold(self, jid="j1", printed=2):
        self.job(jid, "PAID")
        (self.tmp / f"{jid}_print.pdf").write_bytes(pdf_bytes(5))
        res = printer_io.PrintAuditResult("JAM_OR_ERROR", "sem papel", 100, 100 + printed, printed, queue_clear=False)

        def fake(**kw):
            kw["on_sending"](100)
            return res

        with patch("services.print_worker.print_pdf_and_audit", side_effect=fake):
            totem_app._execute_print_job(jid)

    def test_tray_trick_gets_no_refund_while_job_is_in_printer(self):
        self.hold()
        self.assertEqual((db.get_job("j1")["status"], self.gw.refunds), ("RETAINED", []))
        empty = PrinterSnapshot(online=True, status="idle", life_count=102, error_flags=["noPaper"])
        for _ in range(3):
            retained.resolve_retained(empty)
        self.assertEqual(self.gw.refunds, [])
        retained.resolve_retained(PrinterSnapshot(online=True, status="printing", life_count=105))
        self.assertEqual(db.get_job("j1")["status"], "RETAINED")  # ainda imprimindo a última
        retained.resolve_retained(snap(105))  # recolocou o papel e as folhas saíram
        self.assertEqual((db.get_job("j1")["status"], self.gw.refunds), ("COMPLETED", []))

    def test_printer_restart_clears_queue_and_refunds_missing(self):
        self.hold()
        db.update_job("j1", sent_at=(datetime.now() - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S"))
        retained.resolve_retained(snap(102, uptime_seconds=99999))
        self.assertEqual(db.get_job("j1")["status"], "RETAINED")
        for _ in range(3):
            retained.resolve_retained(snap(102, uptime_seconds=40))
        self.wait("j1", "REFUNDED")
        self.assertEqual(self.gw.refunds, [6.0])

    def test_slow_link_does_not_cut_the_job_but_a_stalled_one_does(self):
        import socket

        import printer_io
        clock = [0.0]

        class SlowSocket:
            """Aceita 1.000 bytes por segundo e para de vez ao chegar em `limit`."""

            def __init__(self, limit: int) -> None:
                self.limit, self.got = limit, b""

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def settimeout(self, _):
                pass

            def setsockopt(self, _level, option, value):
                self.buffer = value if option == socket.SO_SNDBUF else None

            def send(self, data) -> int:
                if len(self.got) >= self.limit:
                    raise socket.timeout("timed out")
                clock[0] += 1
                self.got += bytes(data[:1000])
                return min(len(data), 1000)

        def send(size: int, limit: int) -> bytes:
            clock[0], sock = 0.0, SlowSocket(limit)
            self.sock = sock
            with patch.object(printer_io.socket, "create_connection", return_value=sock), patch.object(
                printer_io.time, "monotonic", lambda: clock[0]
            ):
                printer_io._send_raw_9100("x", bytes(range(250)) * (size // 250))
            return sock.got

        # 300 s de envio, sem parar: chega inteiro e na ordem
        self.assertEqual(send(300_000, 10**9), bytes(range(250)) * 1200)
        self.assertLessEqual(self.sock.buffer, 256 * 1024)
        with self.assertRaises(printer_io.PartialSendError):
            send(300_000, 5_000)  # parou no meio
        with self.assertRaises(printer_io.PartialSendError):
            send(2_000_000, 10**9)  # passou do teto
        self.assertLess(len(self.sock.got), 1_000_000)

    def test_scanner_uses_only_the_path_the_printer_returns(self):
        # Pela VPN, o servidor não alcança o IP que a impressora tem na rede da loja
        import scanner_io
        page = MagicMock(status_code=200, content=b"jpeg")
        for loc in ("http://192.168.50.10/eSCL/ScanJobs/7", "/eSCL/ScanJobs/7", "http://mx611.local:80/eSCL/ScanJobs/7/"):
            started = MagicMock(status_code=201, headers={"Location": loc})
            with patch.object(scanner_io.requests, "post", return_value=started), \
                 patch.object(scanner_io.requests, "get", return_value=page) as get, \
                 patch.object(scanner_io.requests, "delete") as delete:
                scanner_io.scan_from_escl("10.8.0.11", source="Platen")
            self.assertEqual(get.call_args[0][0], "http://10.8.0.11/eSCL/ScanJobs/7/NextDocument")
            self.assertEqual(delete.call_args[0][0], "http://10.8.0.11/eSCL/ScanJobs/7")

    def test_tables_are_read_in_blocks_with_fallback(self):
        base = sm.OID_SUPPLY_LVL_BASE
        rows = {f"{base}.{i}": i * 10 for i in range(1, 14)}
        rows["1.3.6.1.2.1.43.99.1"] = 5  # tabela seguinte: não pode entrar no resultado
        keys = sorted(rows, key=lambda o: [int(x) for x in o.split(".")])

        def agent(accepts_bulk, asked):
            def exchange(client, tag, packet):
                asked.append(tag)
                if tag == 0xA5 and accepts_bulk != "sim":
                    if accepts_bulk == "calada":
                        raise socket.timeout()
                    return packet_with([], error=5)
                oid = sm.SimpleSNMP.parse_varbinds(packet)[0][0]
                after = [k for k in keys if [int(x) for x in k.split(".")] > [int(x) for x in oid.split(".")]]
                return packet_with([(k, rows[k]) for k in after[: sm.SNMP_BULK_SIZE if tag == 0xA5 else 1]])
            return exchange

        def packet_with(binds, error=0):
            body = b"".join(sm._enc_seq(0x30, sm._enc_oid(o) + sm._enc_int(v)) for o, v in binds)
            pdu = sm._enc_int(1) + sm._enc_int(error) + sm._enc_int(0) + sm._enc_seq(0x30, body)
            return sm._enc_seq(0x30, sm._enc_int(1) + sm._enc_str("public") + sm._enc_seq(0xA2, pdu))

        expected = {str(i): i * 10 for i in range(1, 14)}
        for accepts, first, later in (("sim", 2, 2), ("recusa", 15, 14), ("calada", 15, 14)):
            asked = []
            with patch.dict(sm._bulk_support, clear=True), patch.object(sm.SimpleSNMP, "_exchange", agent(accepts, asked)):
                client = sm.SimpleSNMP("10.8.0.11")
                self.assertEqual(client.walk(base), expected)
                self.assertEqual(len(asked), first, accepts)
                self.assertEqual(client.walk(base), expected)
                self.assertEqual(len(asked) - first, later, accepts)

        # Já leu em blocos: queda da rede não pode rebaixar a impressora para o jeito lento
        with patch.dict(sm._bulk_support, {"10.8.0.11": True}, clear=True), \
             patch.object(sm.SimpleSNMP, "_exchange", side_effect=socket.timeout):
            with self.assertRaises(socket.timeout):
                sm.SimpleSNMP("10.8.0.11").walk(base)
            self.assertTrue(sm._bulk_support["10.8.0.11"])

    def test_lost_snmp_packet_is_retried_but_reset_is_sent_once(self):
        # Um pacote UDP perdido (Wi-Fi, VPN) não pode derrubar a leitura e estornar um pedido pago
        import socket
        import threading

        import snmp_monitor
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(server.close)
        server.bind(("127.0.0.1", 0))
        server.settimeout(3)
        port, seen = server.getsockname()[1], []

        def drop_first() -> None:
            while len(seen) < 2:
                data, addr = server.recvfrom(4096)
                seen.append(data)
            server.sendto(seen[1], addr)

        worker = threading.Thread(target=drop_first)
        worker.start()
        oid = snmp_monitor.OID_LIFE_COUNT
        client = snmp_monitor.SimpleSNMP("127.0.0.1", port=port, timeout=0.4)
        self.assertEqual(client._request(0xA0, oid)[0], oid)
        worker.join()
        with self.assertRaises(socket.timeout):
            client.set_int(oid, 4)
        server.settimeout(0.3)
        server.recvfrom(4096)
        with self.assertRaises(socket.timeout):
            server.recvfrom(4096)

    def test_empty_queue_refunds_after_quiet_period(self):
        self.hold()
        retained.resolve_retained(snap(102))
        self.assertEqual(db.get_job("j1")["status"], "RETAINED")
        with patch.object(retained, "RETAINED_IDLE_CONFIRM_S", 0):
            retained.resolve_retained(snap(103))  # ainda saiu uma folha: recomeça a contagem
            self.assertEqual(db.get_job("j1")["status"], "RETAINED")
            retained.resolve_retained(snap(103))
        self.wait("j1", "REFUNDED")
        self.assertEqual(self.gw.refunds, [4.0])

    def test_nobody_buys_or_prints_behind_a_held_job(self):
        self.hold()
        self.assertFalse(self.http.get("/api/public/status").json()["available"])
        jid = self.http.post("/api/jobs/upload", files={"file": ("a.pdf", pdf_bytes(), "application/pdf")}).json()["id"]
        self.assertEqual(self.http.post(f"/api/jobs/{jid}/pix").status_code, 503)
        self.job("j2", "PAID")
        (self.tmp / "j2_print.pdf").write_bytes(pdf_bytes())
        with patch("services.print_worker.print_pdf_and_audit") as send:
            totem_app._execute_print_job("j2")
        send.assert_not_called()
        self.assertEqual((db.get_job("j2")["status"], self.gw.refunds), ("REFUNDED", [10.0]))

    def test_physical_stops_keep_queue_flag(self):
        pdf = self.tmp / "x.pdf"
        pdf.write_bytes(pdf_bytes())
        jam = PrinterSnapshot(online=True, status="idle", life_count=101, error_flags=["jammed"])
        seq = iter([snap(100)])
        with patch.object(printer_io, "read_printer_snapshot", lambda **_k: next(seq, jam)), \
             patch.object(printer_io, "find_ghostscript", return_value=None), \
             patch.object(printer_io, "_send_raw_9100"), patch.object(printer_io, "POLL_INTERVAL_SECONDS", 0):
            res = printer_io.print_pdf_and_audit("x", str(pdf), expected_pages=3)
        self.assertEqual((res.status, res.actual_delta, res.queue_clear), ("JAM_OR_ERROR", 1, False))

    def test_circuit_breaker_pauses_after_serial_failures(self):
        for i in range(3):
            self.hold(f"f{i}")
            self.assertEqual(db.get_setting("maintenance_mode"), "1" if i == 2 else "0")
            db.update_job(f"f{i}", status="REFUNDED")
        self.http.post("/api/admin/maintenance", json={"enable": False}, headers=self.admin)
        self.assertEqual(db.get_setting("maintenance_mode"), "0")

    def test_restart_mid_print_and_before_print(self):
        self.job("sent", "PRINTING", count_before=100, sent_at=db.now_iso())
        self.job("paid", "PAID")
        totem_app.run_startup_recovery()
        self.assertEqual(db.get_job("sent")["status"], "RETAINED")
        self.age("paid", 2)
        autonomy.retry_failed_refunds()
        self.assertEqual((db.get_job("paid")["status"], self.gw.refunds), ("REFUNDED", [10.0]))

    def test_order_limit_paper_and_dark_page(self):
        def upload(raw, name="a.pdf"):
            return self.http.post("/api/jobs/upload", files={"file": (name, raw, "application/octet-stream")}).json()["id"]

        jid = upload(pdf_bytes(3))
        r = self.http.post(f"/api/jobs/{jid}/configure", json={"copies": 50})
        self.assertEqual((r.status_code, "100 páginas" in r.json()["detail"]), (400, True))
        with patch("services.watchdog.read_printer_snapshot", lambda **_k: snap(paper_sheets=2)):
            self.assertEqual(self.http.post(f"/api/jobs/{jid}/pix").status_code, 409)
        if printer_io.find_ghostscript():
            self.assertEqual(self.http.post(f"/api/jobs/{jid}/pix").status_code, 200)
            buf = io.BytesIO()
            Image.new("L", (1240, 1754), 0).save(buf, "PDF", resolution=150)
            r = self.http.post(f"/api/jobs/{upload(buf.getvalue())}/pix")
            self.assertEqual((r.status_code, "página 1" in r.json()["detail"]), (400, True))

    def test_only_one_instance(self):
        import instance_lock
        with patch.object(instance_lock, "DATA_DIR", self.tmp):
            first = instance_lock.acquire_instance_lock()
            with self.assertRaises(instance_lock.AlreadyRunning):
                instance_lock.acquire_instance_lock()
            first.close()
            instance_lock.acquire_instance_lock().close()

    def test_daily_backup_is_readable_and_rotates(self):
        self.job()
        folder = self.tmp / "bk"
        folder.mkdir()
        for d in range(1, 20):
            (folder / f"totem_2020-01-{d:02d}.db").write_bytes(b"x")
        with patch.object(maintenance, "BACKUPS_DIR", folder):
            self.assertTrue(maintenance.maybe_daily_backup())
            self.assertFalse(maintenance.maybe_daily_backup())
        files = sorted(folder.glob("*.db"))
        self.assertEqual(len(files), 14)
        with patch.object(db, "DB_PATH", files[-1]):
            self.assertEqual(db.get_job("j1")["amount"], 10.0)


class TestAutonomy(Base):
    """O que antes exigia uma pessoa e agora se resolve sozinho."""

    def setUp(self):
        super().setUp()
        self.sent = []
        for p in (
            patch.object(autonomy, "_blocked_since", None), patch.object(autonomy, "_blocked_title", ""),
            patch.object(autonomy, "_last_search", 0.0), patch.object(autonomy, "_serial_checked_ip", ""),
            patch.object(autonomy, "_public_failures", 0),
            patch.object(alerts, "_get_telegram_creds", return_value=("tok", "TECNICO")),
            patch.object(alerts, "_post_telegram", lambda _t, chat, text: self.sent.append((chat, text)) or (True, "")),
        ):
            p.start()
            self.addCleanup(p.stop)
        alerts.reset_cooldowns()

    def test_refund_retries_alone_and_alerts_only_if_it_persists(self):
        self.job(status="REFUND_ERROR", refund_amount=4.0, refund_attempts=1)
        self.gw.refund_ok = False
        autonomy.retry_failed_refunds()
        self.assertEqual(self.gw.refunds, [])  # ainda não deu 1 min
        for _ in range(3):
            self.age("j1", 61)
            autonomy.retry_failed_refunds()
        time.sleep(0.1)
        self.assertEqual(len(self.sent), 1, self.sent)
        self.gw.refund_ok = True
        self.age("j1", 61)
        autonomy.retry_failed_refunds()
        self.assertEqual((db.get_job("j1")["status"], self.gw.refunds[-1]), ("REFUNDED", 4.0))
        n = len(self.gw.refunds)
        autonomy.retry_failed_refunds()
        self.assertEqual(len(self.gw.refunds), n)

    def _pause(self, minutes_ago, reason="FALHAS_SEGUIDAS"):
        maintenance.set_maintenance(True, reason, db.get_settings(), 100)
        ts = (datetime.now() - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S")
        with db.get_conn() as c:
            c.execute("UPDATE maintenance_logs SET started_at = ? WHERE active = 1", (ts,))

    def test_breaker_resumes_alone_with_growing_pause(self):
        self._pause(5)
        self.assertFalse(maintenance.maybe_resume_after_breaker(True, 100))
        self._pause(16)
        self.assertFalse(maintenance.maybe_resume_after_breaker(False, 100))  # impressora não está pronta
        self.assertTrue(maintenance.maybe_resume_after_breaker(True, 100))
        self.assertEqual(db.get_setting("maintenance_mode"), "0")
        self._pause(16)  # 2ª pausa em 24 h: agora espera 60 min
        self.assertFalse(maintenance.maybe_resume_after_breaker(True, 100))

    def test_human_maintenance_is_never_ended_automatically(self):
        self._pause(600, "TROCA_TONER")
        self.assertFalse(maintenance.maybe_resume_after_breaker(True, 100))

    def test_store_is_told_what_to_do_and_when_it_is_fixed(self):
        db.update_settings({"partner_telegram_chat_id": "LOJA"})
        empty = PrinterSnapshot(online=True, status="idle", life_count=1, error_flags=["noPaper"])
        with patch.object(autonomy, "BLOCKED_ALERT_AFTER_S", 0):
            for _ in range(4):
                autonomy.watch_blocked_printer(empty, False)
            autonomy.watch_blocked_printer(snap(), False)
        time.sleep(0.1)
        self.assertEqual([c for c, _ in self.sent], ["LOJA", "LOJA"])
        self.assertTrue(any("Repor papel" in t for _, t in self.sent))

    def test_held_job_uses_remote_reset_then_gives_money_back(self):
        self.job(status="RETAINED", count_before=100, count_after=102)
        db.update_settings({"snmp_write_community": "segredo"})
        empty = PrinterSnapshot(online=True, status="idle", life_count=102, error_flags=["noPaper"])
        with patch.object(retained, "restart_printer", return_value=False) as reset:
            for minutes, calls in ((5, 0), (11, 1), (12, 1)):
                self.age("j1", minutes, "sent_at")
                retained.resolve_retained(empty)
                self.assertEqual(reset.call_count, calls)
        self.assertEqual(self.gw.refunds, [])
        self.age("j1", 121, "sent_at")
        retained.resolve_retained(PrinterSnapshot(online=False))  # nem precisa estar ligada
        self.wait("j1", "REFUNDED")
        self.assertEqual(self.gw.refunds, [6.0])

    def test_printer_that_changed_ip_is_found(self):
        db.update_settings({"printer_serial": "SN1", "printer_ip": "192.168.0.5"})
        with patch.object(autonomy, "find_printer_by_serial", return_value="192.168.0.77") as find:
            self.assertTrue(autonomy.search_moved_printer(db.get_settings()))
            self.assertFalse(autonomy.search_moved_printer(db.get_settings()))  # não varre a rede sem parar
        self.assertEqual((db.get_setting("printer_ip"), find.call_count), ("192.168.0.77", 1))

    def test_swapped_printer_does_not_count_as_sheets_without_order(self):
        db.update_settings({"printer_serial": "", "last_audited_counter": 500})
        on, off = PrinterSnapshot(online=True, status="idle", life_count=500), PrinterSnapshot(online=False)
        with patch.object(autonomy, "read_serial", return_value="SN1") as read:
            autonomy.remember_serial(on, db.get_settings())
            self.assertEqual(db.get_setting("last_audited_counter"), "500")  # primeira leitura não perde o contador
            autonomy.remember_serial(off, db.get_settings())
            autonomy.remember_serial(on, db.get_settings())
            self.assertEqual(db.get_setting("last_audited_counter"), "500")  # só desligou e ligou
            read.return_value = "SN2"
            autonomy.remember_serial(off, db.get_settings())
            autonomy.remember_serial(on, db.get_settings())
        self.assertEqual((db.get_setting("printer_serial"), db.get_setting("last_audited_counter")), ("SN2", ""))

    def test_serial_search_over_real_udp(self):
        def fake_printer(sock, serial):
            data, addr = sock.recvfrom(4096)
            oid = sm._enc_oid(sm.OID_SERIAL) + b"\x04" + sm._enc_len(len(serial)) + serial
            pdu = sm._enc_seq(0xA2, sm._enc_int(1) + sm._enc_int(0) * 2 + sm._enc_seq(0x30, sm._enc_seq(0x30, oid)))
            sock.sendto(sm._enc_seq(0x30, sm._enc_int(1) + sm._enc_str("public") + pdu), addr)

        a, b = (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(2))
        a.bind(("127.0.0.31", 0))
        port = a.getsockname()[1]
        b.bind(("127.0.0.32", port))
        for sock, serial in ((a, b"OUTRA"), (b, b"SN1")):
            self.addCleanup(sock.close)
            threading.Thread(target=fake_printer, args=(sock, serial), daemon=True).start()
        self.assertEqual(sm.find_printer_by_serial("SN1", "127.0.0.9", port=port), "127.0.0.32")
        self.assertIsNone(sm.find_printer_by_serial("SN1", "8.8.8.8", port=port))  # nunca varre a internet

    def test_health_reports_frozen_loop(self):
        self.assertEqual(self.http.get("/health").status_code, 200)
        with patch.dict(state.live_state, {"beat_watchdog": time.monotonic() - 9999}):
            self.assertEqual(self.http.get("/health").status_code, 503)

    def test_public_url_down_alerts_once(self):
        with patch.object(autonomy.requests, "get", return_value=MagicMock(status_code=502)):
            for _ in range(5):
                autonomy._heartbeat({"public_base_url": "https://x"})
        time.sleep(0.1)
        self.assertEqual(len(self.sent), 1)

    def test_remote_restart_endpoint(self):
        url = "/api/admin/restart-printer"
        self.assertEqual(self.http.post(url).status_code, 401)
        self.assertEqual(self.http.post(url, headers=self.admin).status_code, 400)
        db.update_settings({"snmp_write_community": "w"})
        with patch.object(admin_mod, "restart_printer", return_value=True):
            self.assertTrue(self.http.post(url, headers=self.admin).json()["ok"])
        self.assertNotIn('"w"', self.http.get("/api/admin/settings", headers=self.admin).text)


class TestInterface(Base):
    def test_customer_sees_time_left_to_pay(self):
        self.job(status="AWAITING_PAYMENT", pix_code="x")
        self.age("j1", 4)
        left = self.http.get("/api/jobs/j1").json()["pix_expires_in"]
        self.assertTrue(350 <= left <= 360, left)

    def test_pages_are_zoomable_and_do_not_reveal_pins(self):
        for path in ("/", "/admin", "/parceiro", "/visor"):
            html = self.http.get(path).text
            self.assertNotIn("user-scalable=no", html, path)
            self.assertNotIn("PIN inicial", html, path)
            self.assertIn("/static/theme.js", html, path)


class TestSupervisor(unittest.TestCase):
    SERVER = (
        "import http.server,sys,time\n"
        "n=[0]\n"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "  def do_GET(s):\n"
        "    n[0]+=1\n"
        "    if n[0]>1: time.sleep(60)\n"
        "    s.send_response(200); s.end_headers()\n"
        "  def log_message(*a): pass\n"
        "http.server.HTTPServer(('127.0.0.1',int(sys.argv[1])),H).serve_forever()\n"
    )

    def test_crash_returns_exit_code(self):
        self.assertEqual(supervisor.run_once([sys.executable, "-c", "import sys; sys.exit(7)"], "http://127.0.0.1:9", 5), 7)

    def test_frozen_server_is_killed_and_port_released(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with patch.object(supervisor, "healthy", side_effect=[True, False, False, False, False]):
            code = supervisor.run_once([sys.executable, "-c", self.SERVER, str(port)], "http://x", 0.5)
        self.assertEqual(code, -1)
        end = time.monotonic() + 5
        while time.monotonic() < end:
            with socket.socket() as s:
                s.settimeout(0.3)
                if s.connect_ex(("127.0.0.1", port)) != 0:
                    return
            time.sleep(0.1)
        self.fail("o processo travado continuou vivo segurando a porta")


class TestPrinter(Base):
    def _print(self, counts, send=None, **kw):
        pdf = self.tmp / "x.pdf"
        pdf.write_bytes(pdf_bytes())
        seq = [snap(100)] + [snap(c, "printing") for c in counts]
        it = iter(seq)
        last = [seq[-1]]

        def read(**_k):
            last[0] = next(it, snap(last[0].life_count))
            return last[0]

        with patch.object(printer_io, "read_printer_snapshot", read), \
             patch.object(printer_io, "find_ghostscript", return_value=None), \
             patch.object(printer_io, "_send_raw_9100", side_effect=send), \
             patch.object(printer_io, "POLL_INTERVAL_SECONDS", 0), \
             patch.object(printer_io, "IDLE_SETTLE_SECONDS", 0), \
             patch.object(printer_io, "FINAL_CONFIRM_DELAY_SECONDS", 0):
            return printer_io.print_pdf_and_audit("x", str(pdf), **kw)

    def test_duplex_per_sheet_counts_every_sheet(self):
        kw = dict(expected_pages=8, duplex=True, duplex_counter_mode="per_sheet")
        self.assertEqual(self._print([101, 102, 103, 104], **kw).status, "SUCCESS")
        half = self._print([101, 102], **kw)
        self.assertEqual((half.status, half.actual_delta), ("COUNTER_MISMATCH", 2))

    def test_worker_and_printer_agree_on_expected_sheets(self):
        s = {"duplex_counter_mode": "per_sheet"}
        self.assertEqual(totem_app_expected({"selected_pages": 8, "copies": 2, "duplex": 1}, s), 8)
        self.assertEqual(totem_app_expected({"selected_pages": 3, "copies": 1, "duplex": 1}, s), 2)
        self.assertEqual(totem_app_expected({"selected_pages": 3, "copies": 1, "duplex": 1}, {}), 3)

    def test_connection_lost_midway_refunds_only_missing(self):
        res = self._print([101], send=printer_io.PartialSendError("caiu"), expected_pages=1, copies=2)
        self.assertEqual((res.status, res.actual_delta), ("COUNTER_MISMATCH", 1))

    def test_connection_refused_is_send_error(self):
        with patch("printer_io.socket.create_connection", side_effect=ConnectionRefusedError()):
            with self.assertRaises(ConnectionRefusedError):
                printer_io._send_raw_9100("x", b"p", copies=2)

    def test_malformed_snmp_is_offline_not_crash(self):
        with patch("snmp_monitor.SimpleSNMP.get", side_effect=IndexError()):
            self.assertFalse(read_printer_snapshot("x").online)


class TestSecurity(Base):
    def req(self, peer, **headers):
        return SimpleNamespace(headers={k.replace("_", "-"): v for k, v in headers.items()}, client=SimpleNamespace(host=peer))

    def test_forged_headers_do_not_change_ip(self):
        ip = security.get_client_ip
        self.assertEqual(ip(self.req("8.8.8.8", cf_connecting_ip="1.1.1.1", x_forwarded_for="1.1.1.1")), "8.8.8.8")
        self.assertEqual(ip(self.req("127.0.0.1", cf_connecting_ip="1.1.1.1", x_forwarded_for="1.1.1.1, 9.9.9.9")), "9.9.9.9")
        self.assertEqual(ip(self.req("2001:db8::1")), ip(self.req("2001:db8::ffff")))

    def test_lockout_survives_header_rotation(self):
        codes = [
            self.http.post("/api/admin/login", json={"pin": "9999"}, headers={"CF-Connecting-IP": f"1.1.1.{i}"}).status_code
            for i in range(7)
        ]
        self.assertEqual(codes, [401] * 5 + [429] * 2)

    def test_non_ascii_pin_is_refused_not_500(self):
        self.assertEqual(self.http.post("/api/admin/login", json={"pin": "ção1"}).status_code, 401)

    def test_real_pix_requires_strong_pins(self):
        post = lambda body: self.http.post("/api/admin/settings", json=body, headers=self.admin).status_code
        self.assertEqual(post({"pix_mode": "MERCADO_PAGO"}), 400)
        self.assertEqual(db.get_setting("pix_mode"), "MOCK")
        self.assertEqual(post({"pix_mode": "MERCADO_PAGO", "admin_pin": "abc12345", "partner_pin": "7391"}), 200)

    def test_secrets_are_masked_and_preserved(self):
        db.update_settings({"mp_access_token": "SEGREDO"})
        s = self.http.get("/api/admin/settings", headers=self.admin).json()
        self.assertNotIn("SEGREDO", str(s))
        self.assertNotIn("presence_secret", s)
        r = self.http.post("/api/admin/settings", json={**s, "admin_pin": ""}, headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((db.get_setting("mp_access_token"), db.get_setting("admin_pin")), ("SEGREDO", "1234"))

    def test_saving_settings_keeps_running_maintenance(self):
        self.http.post("/api/admin/maintenance", json={"enable": True}, headers=self.admin)
        self.http.post("/api/admin/settings", json={"maintenance_mode": "1", "price_first_page": "2"}, headers=self.admin)
        self.assertIsNotNone(db.get_active_maintenance())

    def test_public_job_hides_internal_fields(self):
        self.job(pix_e2e_id="E2E", pix_code="000201PIX", message="detalhe")
        out = self.http.get("/api/jobs/j1").json()
        for k in ("pix_txid", "pix_e2e_id", "count_before", "download_token"):
            self.assertNotIn(k, out)
        self.assertIn("<svg", out["pix_qr_svg"])

    def test_scanner_presence_code_cannot_be_bypassed(self):
        db.update_settings({"require_scan_presence_code": "1"})
        jid = self.http.post("/api/jobs/upload", files={"file": ("a.pdf", pdf_bytes(), "application/pdf")}).json()["id"]
        with patch("scanner_io.scan_from_escl") as scan:
            r = self.http.post("/api/jobs/scan", json={"job_id": jid})
        self.assertEqual(r.status_code, 404)
        scan.assert_not_called()

    def test_oversized_body_is_cut(self):
        def chunks():
            for _ in range(45):
                yield b"x" * (1024 * 1024)
        r = self.http.post("/api/webhooks/inter", content=chunks())
        self.assertIn(r.status_code, (200, 413))
        r = self.http.post("/api/jobs/upload", content=chunks(), headers={"Content-Type": "multipart/form-data; boundary=x"})
        self.assertIn(r.status_code, (400, 413))
        r = self.http.post("/api/jobs/upload", content=b"x", headers={"Content-Length": "99999999"})
        self.assertEqual(r.status_code, 413)

    def test_security_headers_and_no_docs(self):
        r = self.http.get("/")
        self.assertEqual(r.headers["x-frame-options"], "DENY")
        self.assertIn("frame-ancestors 'none'", r.headers["content-security-policy"])
        for path in ("/docs", "/openapi.json"):
            self.assertEqual(self.http.get(path).status_code, 404)

    def test_csv_formula_injection(self):
        self.job(status="COMPLETED", filename="=HYPERLINK(1)")
        text = self.http.get("/api/admin/export-csv", headers=self.admin).content.decode("utf-8-sig")
        self.assertIn(";'=HYPERLINK(1);", text)

    def test_public_errors_do_not_leak_details(self):
        offline = PrinterSnapshot(online=False, block_reason="Sem resposta SNMP: 192.168.14.134")
        with patch.dict(state.live_state, {"snapshot": offline}):
            self.assertNotIn("SNMP", self.http.get("/api/public/status").json()["reason"])

    def test_visor_rejects_bad_numbers_and_pin_in_url(self):
        r = self.http.post("/api/visor/config", json={"width": "abc"}, headers=self.admin)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.http.get("/api/visor/image?pin=1234").status_code, 401)

    def test_photo_upload_still_works(self):
        buf = io.BytesIO()
        Image.new("RGB", (1200, 900), (10, 90, 200)).save(buf, "JPEG")
        r = self.http.post("/api/jobs/upload", files={"file": ("f.jpg", buf.getvalue(), "image/jpeg")})
        self.assertEqual((r.status_code, r.json()["job_type"]), (200, "IMAGE"))


def totem_app_expected(job, settings):
    from services.print_worker import expected_counter_delta
    return expected_counter_delta(job, settings)


if __name__ == "__main__":
    unittest.main()
