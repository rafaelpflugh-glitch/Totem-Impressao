import io
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from PIL import Image
from pypdf import PdfWriter

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import alerts
import app as totem_app
import database as db
import pdf_tools
import printer_io
import scanner_io
import security
import snmp_monitor


def _make_img_bytes(mode: str, size: tuple, fmt: str = "PNG") -> bytes:
    buf = io.BytesIO()
    if mode == "RGBA":
        img = Image.new("RGBA", size, (220, 40, 80, 128))
    elif mode == "CMYK":
        img = Image.new("CMYK", size, (10, 80, 90, 0))
    elif mode == "I;16":
        img = Image.new("I;16", size, 32768)
    else:
        img = Image.new(mode, size, (30, 120, 220) if mode == "RGB" else 128)
    img.save(buf, format=fmt)
    return buf.getvalue()


class TestSnmpAndColorDetection(unittest.TestCase):
    def test_cp850_mojibake_fix(self):
        raw = b"Kit manuten\x87\xc6o"
        self.assertEqual(snmp_monitor._as_text(raw), "Kit manutenção")

    def test_double_utf8_mojibake_fix(self):
        broken = "Kit manutenção".encode("utf-8").decode("latin-1").encode("utf-8")
        self.assertEqual(snmp_monitor._as_text(broken), "Kit manutenção")

    def test_color_detection(self):
        color_supplies = {
            "Toner preto": 80,
            "Toner ciano": 65,
            "Toner magenta": 70,
            "Toner amarelo": 55,
        }
        mono_supplies = {
            "Toner preto": 80,
            "Unid. imagem": 90,
            "Kit manutenção": 50,
        }
        self.assertTrue(snmp_monitor._detect_color_from_supplies(color_supplies))
        self.assertFalse(snmp_monitor._detect_color_from_supplies(mono_supplies))


class TestPdfTools(unittest.TestCase):
    def test_rgba_cmyk_16bit_color_and_gray(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            for name, raw in [
                ("rgba.png", _make_img_bytes("RGBA", (1200, 1000), "PNG")),
                ("cmyk.jpg", _make_img_bytes("CMYK", (1200, 1000), "JPEG")),
                ("png16.png", _make_img_bytes("I;16", (1200, 1000), "PNG")),
                ("webp.webp", _make_img_bytes("RGB", (1200, 1000), "WEBP")),
            ]:
                for cm in ("gray", "color"):
                    dst = td_path / f"{name}_{cm}.pdf"
                    pages = pdf_tools.image_to_a4_pdf(raw, dst, color_mode=cm)
                    self.assertEqual(pages, 1)
                    self.assertTrue(dst.exists() and dst.stat().st_size > 0)

    def test_low_res_warning(self):
        small = _make_img_bytes("RGB", (640, 480), "PNG")
        large = _make_img_bytes("RGB", (1200, 900), "PNG")
        _, _, warn_small = pdf_tools.inspect_image_resolution(small)
        _, _, warn_large = pdf_tools.inspect_image_resolution(large)
        self.assertIsNotNone(warn_small)
        self.assertIn("640", warn_small)
        self.assertIsNone(warn_large)

    def test_id_front_back_color(self):
        with tempfile.TemporaryDirectory() as td:
            dst = Path(td) / "id_color.pdf"
            b1 = _make_img_bytes("RGB", (1200, 800), "JPEG")
            b2 = _make_img_bytes("RGBA", (1200, 800), "PNG")
            self.assertEqual(pdf_tools.id_front_back_to_a4_pdf(b1, b2, dst, color_mode="color"), 1)
            self.assertTrue(dst.exists() and dst.stat().st_size > 0)

    def test_invalid_and_oversized_pdf(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.pdf"
            bad.write_bytes(b"%PDF-1.4 lixo corrompido")
            with self.assertRaises(ValueError):
                pdf_tools.count_pdf_pages(bad)

            big = Path(td) / "big.pdf"
            writer = PdfWriter()
            for _ in range(51):
                writer.add_blank_page(width=595, height=842)
            with open(big, "wb") as f:
                writer.write(f)
            with self.assertRaises(ValueError):
                pdf_tools.count_pdf_pages(big)


class TestAntiFraudAndColorPrint(unittest.TestCase):
    def test_pjl_color_vs_bw(self):
        pjl_bw = printer_io._wrap_pjl(b"BODY", "POSTSCRIPT", "JOB1", duplex=False, color_mode="bw")
        pjl_cor = printer_io._wrap_pjl(b"BODY", "POSTSCRIPT", "JOB2", duplex=True, color_mode="color")
        self.assertIn(b"@PJL SET RENDERMODE=GRAYSCALE", pjl_bw)
        self.assertIn(b"@PJL SET LIMAGEENHANCE=ON", pjl_bw)
        self.assertIn(b"@PJL SET RENDERMODE=COLOR", pjl_cor)
        self.assertIn(b"@PJL SET DUPLEX=ON", pjl_cor)

    def test_door_open_after_sheet_exits_is_success(self):
        with tempfile.TemporaryDirectory() as td:
            pdf = Path(td) / "doc.pdf"
            pdf.write_bytes(b"%PDF-1.4 test")
            snaps = [
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=100, can_accept_job=True),
                snmp_monitor.PrinterSnapshot(
                    online=True, status="idle", life_count=101, error_flags=["doorOpen"], can_accept_job=False
                ),
            ]
            with patch.object(printer_io, "read_printer_snapshot", side_effect=snaps), \
                 patch.object(printer_io, "find_ghostscript", return_value=None), \
                 patch.object(printer_io, "_send_raw_9100"), \
                 patch.object(printer_io.time, "sleep"):
                res = printer_io.print_pdf_and_audit("127.0.0.1", str(pdf), expected_pages=1, color_mode="color")
            self.assertEqual(res.status, "SUCCESS")
            self.assertEqual(res.actual_delta, 1)

    def test_offline_after_send_is_pending_audit(self):
        with tempfile.TemporaryDirectory() as td:
            pdf = Path(td) / "doc.pdf"
            pdf.write_bytes(b"%PDF-1.4 test")
            snaps = [
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=200, can_accept_job=True),
                snmp_monitor.PrinterSnapshot(online=False),
                snmp_monitor.PrinterSnapshot(online=False),
                snmp_monitor.PrinterSnapshot(online=False),
                snmp_monitor.PrinterSnapshot(online=False),
            ]
            with patch.object(printer_io, "read_printer_snapshot", side_effect=snaps), \
                 patch.object(printer_io, "find_ghostscript", return_value=None), \
                 patch.object(printer_io, "_send_raw_9100"), \
                 patch.object(printer_io.time, "sleep"):
                res = printer_io.print_pdf_and_audit("127.0.0.1", str(pdf), expected_pages=1)
            self.assertEqual(res.status, "PENDING_AUDIT")

    def test_proportional_refund_math(self):
        # 5 páginas a R$ 10,00 -> 3 saíram, 2 falharam -> devolve R$ 4,00
        self.assertEqual(totem_app.calc_proportional_refund(10.00, 5, 3), 4.00)
        self.assertEqual(totem_app.calc_proportional_refund(10.00, 5, 0), 10.00)
        self.assertEqual(totem_app.calc_proportional_refund(10.00, 5, 5), 0.00)

    def test_nopaper_midjob_recovers_to_success(self):
        with tempfile.TemporaryDirectory() as td:
            pdf = Path(td) / "doc.pdf"
            pdf.write_bytes(b"%PDF-1.4 test")
            snaps = [
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=300, can_accept_job=True),
                snmp_monitor.PrinterSnapshot(online=True, status="printing", life_count=301, can_accept_job=False),
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=301, error_flags=["noPaper"], can_accept_job=False),
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=301, error_flags=["inputTrayMissing"], can_accept_job=False),
                snmp_monitor.PrinterSnapshot(online=True, status="warmup", life_count=301, can_accept_job=False),
                snmp_monitor.PrinterSnapshot(online=True, status="printing", life_count=302, can_accept_job=False),
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=303, can_accept_job=True),
            ]
            progress_msgs = []
            alert_flags = []
            with patch.object(printer_io, "read_printer_snapshot", side_effect=snaps), \
                 patch.object(printer_io, "find_ghostscript", return_value=None), \
                 patch.object(printer_io, "_send_raw_9100"), \
                 patch.object(printer_io.time, "sleep"):
                res = printer_io.print_pdf_and_audit(
                    "127.0.0.1",
                    str(pdf),
                    expected_pages=3,
                    on_progress=progress_msgs.append,
                    on_recoverable_alert=alert_flags.append,
                )
            self.assertEqual(res.status, "SUCCESS")
            self.assertEqual(res.actual_delta, 3)
            self.assertTrue(any("Sem papel" in m for m in progress_msgs))
            self.assertTrue(any("Gaveta" in m for m in progress_msgs))
            self.assertTrue(any("noPaper" in f for f in alert_flags))

    def test_nopaper_with_service_requested_is_not_fatal(self):
        # Sinais reais da MX611 sem papel: serviceRequested vem junto e não pode abortar o pedido
        S = snmp_monitor.PrinterSnapshot
        flags = ["inputTrayEmpty", "noPaper", "offline", "serviceRequested"]

        def run(snaps):
            with tempfile.TemporaryDirectory() as td:
                pdf = Path(td) / "doc.pdf"
                pdf.write_bytes(b"%PDF-1.4 test")
                with patch.object(printer_io, "read_printer_snapshot", side_effect=snaps), \
                     patch.object(printer_io, "find_ghostscript", return_value=None), \
                     patch.object(printer_io, "_send_raw_9100"), \
                     patch.object(printer_io.time, "sleep"):
                    return printer_io.print_pdf_and_audit("127.0.0.1", str(pdf), expected_pages=3).status

        first = S(online=True, status="idle", life_count=300, can_accept_job=True)
        empty = S(online=True, status="other", life_count=301, error_flags=flags)
        self.assertEqual(run([first, empty, empty, empty, S(online=True, status="idle", life_count=303)]), "SUCCESS")
        # Sinais reais com a tampa aberta: o toner "some" até fechar
        door = S(online=True, status="other", life_count=301,
                 error_flags=["doorOpen", "markerSupplyMissing", "noToner", "offline"])
        self.assertEqual(run([first, door, door, door, S(online=True, status="idle", life_count=303)]), "SUCCESS")
        jam = S(online=True, status="other", life_count=301, error_flags=["doorOpen", "jammed"])
        self.assertEqual(run([first, jam, jam]), "JAM_OR_ERROR")
        no_toner = S(online=True, status="other", life_count=301, error_flags=["noToner"])
        self.assertEqual(run([first, no_toner, no_toner]), "JAM_OR_ERROR")
        # Sozinho, continua sendo defeito
        alone = S(online=True, status="other", life_count=301, error_flags=["serviceRequested"])
        self.assertEqual(run([first, alone, alone]), "JAM_OR_ERROR")

    def test_blank_sheet_after_door_open_waits_for_last_page(self):
        # MX611: a folha que passava na abertura sai em branco e conta (+4 num pedido de 3)
        S = snmp_monitor.PrinterSnapshot
        snaps = [
            S(online=True, status="idle", life_count=300, can_accept_job=True),
            S(online=True, status="other", life_count=301, error_flags=["doorOpen", "noToner"]),
            S(online=True, status="printing", life_count=303),
            S(online=True, status="printing", life_count=304),
            S(online=True, status="idle", life_count=304, can_accept_job=True),
        ]
        with tempfile.TemporaryDirectory() as td:
            pdf = Path(td) / "doc.pdf"
            pdf.write_bytes(b"%PDF-1.4 test")
            with patch.object(printer_io, "read_printer_snapshot", side_effect=snaps), \
                 patch.object(printer_io, "find_ghostscript", return_value=None), \
                 patch.object(printer_io, "_send_raw_9100"), \
                 patch.object(printer_io.time, "sleep"):
                res = printer_io.print_pdf_and_audit("127.0.0.1", str(pdf), expected_pages=3)
        self.assertEqual((res.status, res.count_after), ("SUCCESS", 304))

    def test_paper_refill_completes_even_if_printer_is_turned_off_next(self):
        # Bancada: repôs o papel, a última folha saiu e a impressora foi desligada em seguida
        S = snmp_monitor.PrinterSnapshot
        snaps = [
            S(online=True, status="idle", life_count=300, can_accept_job=True),
            S(online=True, status="other", life_count=301, error_flags=["noPaper", "serviceRequested"]),
            S(online=True, status="printing", life_count=302),
        ] + [S(online=False)] * 5
        with tempfile.TemporaryDirectory() as td:
            pdf = Path(td) / "doc.pdf"
            pdf.write_bytes(b"%PDF-1.4 test")
            with patch.object(printer_io, "read_printer_snapshot", side_effect=snaps), \
                 patch.object(printer_io, "find_ghostscript", return_value=None), \
                 patch.object(printer_io, "_send_raw_9100"), \
                 patch.object(printer_io.time, "sleep"):
                res = printer_io.print_pdf_and_audit("127.0.0.1", str(pdf), expected_pages=2)
        self.assertEqual(res.status, "SUCCESS")

    def test_door_bounce_exhausts_accumulated_budget(self):
        # Espertinho abrindo e fechando tampa repetidamente não pode travar o totem para sempre
        with tempfile.TemporaryDirectory() as td:
            pdf = Path(td) / "doc.pdf"
            pdf.write_bytes(b"%PDF-1.4 test")
            snaps = [
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=400, can_accept_job=True),
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=401, error_flags=["doorOpen"]),
                snmp_monitor.PrinterSnapshot(online=True, status="printing", life_count=401),
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=401, error_flags=["doorOpen"]),
                snmp_monitor.PrinterSnapshot(online=True, status="printing", life_count=401),
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=401, error_flags=["doorOpen"]),
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=401, error_flags=["doorOpen"]),
            ]
            with patch.object(printer_io, "read_printer_snapshot", side_effect=snaps), \
                 patch.object(printer_io, "find_ghostscript", return_value=None), \
                 patch.object(printer_io, "_send_raw_9100"), \
                 patch.object(printer_io, "POLL_INTERVAL_SECONDS", 1.5), \
                 patch.object(printer_io, "RECOVERY_BUDGET_SECONDS", 4.5), \
                 patch.object(printer_io.time, "sleep"):
                res = printer_io.print_pdf_and_audit("127.0.0.1", str(pdf), expected_pages=3)
            self.assertEqual(res.status, "JAM_OR_ERROR")
            self.assertEqual(res.actual_delta, 1)
            self.assertIn("retido na fila", res.message)

    def test_snmp_counter_delay_after_idle_recovers_success(self):
        # Impressora volta para idle, mas contador SNMP só atualiza 10s depois (dentro da janela de 14s)
        with tempfile.TemporaryDirectory() as td:
            pdf = Path(td) / "doc.pdf"
            pdf.write_bytes(b"%PDF-1.4 test")
            fake_clock = [100.0]

            def fake_monotonic():
                return fake_clock[0]

            def fake_sleep(sec):
                fake_clock[0] += sec

            snaps = [
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=500, can_accept_job=True),
                snmp_monitor.PrinterSnapshot(online=True, status="printing", life_count=500),
                # 6 ciclos de 1.5s = 9s em idle ainda com contador parado (delay SNMP)
                *[snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=500) for _ in range(6)],
                # No 7º ciclo (~10.5s), o contador finalmente sobe!
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=501),
            ]
            with patch.object(printer_io, "read_printer_snapshot", side_effect=snaps), \
                 patch.object(printer_io, "find_ghostscript", return_value=None), \
                 patch.object(printer_io, "_send_raw_9100"), \
                 patch.object(printer_io.time, "monotonic", side_effect=fake_monotonic), \
                 patch.object(printer_io.time, "sleep", side_effect=fake_sleep):
                res = printer_io.print_pdf_and_audit("127.0.0.1", str(pdf), expected_pages=1)
            self.assertEqual(res.status, "SUCCESS")
            self.assertEqual(res.actual_delta, 1)

    def test_warmup_calibration_extends_deadline_and_succeeds(self):
        # Máquina colorida entra em warmup/calibração além do timeout inicial, mas prazo estende e conclui
        with tempfile.TemporaryDirectory() as td:
            pdf = Path(td) / "doc.pdf"
            pdf.write_bytes(b"%PDF-1.4 test")
            fake_clock = [1000.0]

            def fake_monotonic():
                return fake_clock[0]

            def fake_sleep(sec):
                fake_clock[0] += sec

            snaps = [
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=600, can_accept_job=True),
                *[snmp_monitor.PrinterSnapshot(online=True, status="warmup", life_count=600) for _ in range(15)],
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=601),
            ]
            with patch.object(printer_io, "read_printer_snapshot", side_effect=snaps), \
                 patch.object(printer_io, "find_ghostscript", return_value=None), \
                 patch.object(printer_io, "_send_raw_9100"), \
                 patch.object(printer_io.time, "monotonic", side_effect=fake_monotonic), \
                 patch.object(printer_io.time, "sleep", side_effect=fake_sleep):
                res = printer_io.print_pdf_and_audit("127.0.0.1", str(pdf), expected_pages=1, timeout_seconds=10.0)
            self.assertEqual(res.status, "SUCCESS")
            self.assertEqual(res.actual_delta, 1)

    def test_final_confirmation_read_catches_late_counter(self):
        # Contador só aparece na releitura final após a janela idle_settle
        with tempfile.TemporaryDirectory() as td:
            pdf = Path(td) / "doc.pdf"
            pdf.write_bytes(b"%PDF-1.4 test")
            fake_clock = [2000.0]

            def fake_monotonic():
                return fake_clock[0]

            def fake_sleep(sec):
                fake_clock[0] += sec

            snaps = [
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=700, can_accept_job=True),
                snmp_monitor.PrinterSnapshot(online=True, status="printing", life_count=700),
                *[snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=700) for _ in range(11)],
                # Releitura final de confirmação (2s depois) pega +1!
                snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=701),
            ]
            with patch.object(printer_io, "read_printer_snapshot", side_effect=snaps), \
                 patch.object(printer_io, "find_ghostscript", return_value=None), \
                 patch.object(printer_io, "_send_raw_9100"), \
                 patch.object(printer_io.time, "monotonic", side_effect=fake_monotonic), \
                 patch.object(printer_io.time, "sleep", side_effect=fake_sleep):
                res = printer_io.print_pdf_and_audit("127.0.0.1", str(pdf), expected_pages=1)
            self.assertEqual(res.status, "SUCCESS")
            self.assertEqual(res.actual_delta, 1)


class TestPwaEndpoints(unittest.TestCase):
    def test_pwa_icons_and_manifest(self):
        png192 = totem_app._render_pwa_icon_png(192, False)
        png512 = totem_app._render_pwa_icon_png(512, True)
        self.assertTrue(png192.startswith(b"\x89PNG"))
        self.assertTrue(png512.startswith(b"\x89PNG"))
        img = Image.open(io.BytesIO(png192))
        self.assertEqual(img.size, (192, 192))

        sw = totem_app.service_worker()
        self.assertEqual(sw.status_code, 200)
        self.assertIn(b"self.addEventListener", sw.body)

        man = totem_app.client_manifest()
        self.assertEqual(man.status_code, 200)
        self.assertIn(b"share_target", man.body)
        self.assertIn(b"/icon-192.png", man.body)


class TestSecurityAndAlerts(unittest.TestCase):
    def setUp(self):
        security.pin_guard.reset()
        security.rate_limiter.reset()
        alerts.reset_cooldowns()

    def test_pin_bruteforce_lockout(self):
        for i in range(4):
            self.assertFalse(security.pin_guard.record_failure("admin", "1.2.3.4"))
        # 5ª falha dispara bloqueio
        self.assertTrue(security.pin_guard.record_failure("admin", "1.2.3.4"))
        with self.assertRaises(HTTPException) as ctx:
            security.pin_guard.assert_not_locked("admin", "1.2.3.4")
        self.assertEqual(ctx.exception.status_code, 429)
        # Outro IP continua livre
        security.pin_guard.assert_not_locked("admin", "5.6.7.8")

    def test_rate_limiter_blocks_spam(self):
        for _ in range(3):
            security.rate_limiter.check_or_raise("upload", "9.9.9.9", max_calls=3, window_seconds=60)
        with self.assertRaises(HTTPException) as ctx:
            security.rate_limiter.check_or_raise("upload", "9.9.9.9", max_calls=3, window_seconds=60)
        self.assertEqual(ctx.exception.status_code, 429)

    def test_presence_code_rotation_and_grace_window(self):
        secret = "segredo_bancada_teste"
        now = 1_800_000_000.0
        code_now, ttl = security.current_presence_code(secret, now_ts=now)
        self.assertEqual(len(code_now), 4)
        self.assertTrue(code_now.isdigit())
        self.assertGreaterEqual(ttl, 1)
        self.assertTrue(security.verify_presence_code(secret, code_now, now_ts=now))
        # Ainda válido na janela imediatamente seguinte (tolerância na virada)
        self.assertTrue(
            security.verify_presence_code(secret, code_now, now_ts=now + security.PRESENCE_STEP_SECONDS)
        )
        # Inválido duas janelas depois
        self.assertFalse(
            security.verify_presence_code(secret, code_now, now_ts=now + 2 * security.PRESENCE_STEP_SECONDS)
        )
        self.assertFalse(security.verify_presence_code(secret, "abcd", now_ts=now))

    def test_download_token_verification(self):
        tok = security.new_download_token()
        self.assertTrue(security.verify_download_token(tok, tok))
        self.assertFalse(security.verify_download_token(tok, tok + "x"))
        self.assertFalse(security.verify_download_token(tok, ""))

    def test_giant_pdf_bomb_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            bomb = Path(td) / "bomb.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=9000, height=9000)
            with open(bomb, "wb") as f:
                writer.write(f)
            with self.assertRaises(ValueError):
                pdf_tools.count_pdf_pages(bomb)

    def test_expired_job_and_late_payment_refund_atomicity(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_db = Path(td) / "test_totem.db"
            with patch.object(db, "DB_PATH", tmp_db):
                db.init_db()
                db.create_job(
                    {
                        "id": "expjob01",
                        "machine_id": "m1",
                        "filename": "boleto.pdf",
                        "job_type": "PDF",
                        "orig_pages": 1,
                        "page_range": "",
                        "selected_pages": 1,
                        "copies": 1,
                        "duplex": False,
                        "color_mode": "bw",
                        "total_billable_pages": 1,
                        "amount": 2.0,
                        "status": "AWAITING_PAYMENT",
                    }
                )
                # Força timestamp antigo para simular expiração
                with db.get_conn() as conn:
                    conn.execute(
                        "UPDATE jobs SET updated_at = '2020-01-01 00:00:00' WHERE id = 'expjob01'"
                    )
                expired = db.expire_stale_awaiting_jobs(expire_minutes=10)
                self.assertEqual(expired, ["expjob01"])
                self.assertEqual(db.get_job("expjob01")["status"], "EXPIRED")
                # Só o 1º webhook atrasado consegue travar o estorno (evita estorno duplo)
                self.assertTrue(db.claim_late_payment_refund("expjob01", "late1"))
                self.assertFalse(db.claim_late_payment_refund("expjob01", "late2"))

    def test_telegram_alert_cooldown_antispam(self):
        with patch.object(alerts, "_get_telegram_creds", return_value=("tok", "123")), \
             patch.object(alerts, "_post_telegram", return_value=(True, "ok")):
            first = alerts.send_alert("low_supply", "Toner", "10%", cooldown_seconds=1800)
            second = alerts.send_alert("low_supply", "Toner", "10%", cooldown_seconds=1800)
            forced = alerts.send_alert("low_supply", "Toner", "10%", cooldown_seconds=1800, force=True)
            self.assertTrue(first)
            self.assertFalse(second)
            self.assertTrue(forced)


def _fake_request(ip: str = "10.0.0.5"):
    return SimpleNamespace(headers={}, client=SimpleNamespace(host=ip))


def _escl_status_xml(adf_state: str, state: str = "Idle") -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<scan:ScannerStatus xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03"
                    xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm">
  <pwg:Version>2.5</pwg:Version>
  <pwg:State>{state}</pwg:State>
  <scan:AdfState>{adf_state}</scan:AdfState>
</scan:ScannerStatus>""".encode("utf-8")


class TestScannerAdfOnly(unittest.TestCase):
    def setUp(self):
        security.rate_limiter.reset()
        alerts.reset_cooldowns()

    def test_adf_empty_returns_409_without_telegram(self):
        mock_resp = MagicMock(status_code=200, content=_escl_status_xml("ScannerAdfEmpty"))
        fake_settings = {
            "machine_id": "m1",
            "machine_mode": "ONLINE",
            "printer_ip": "192.168.14.134",
            "allow_flatbed": "0",
            "require_scan_presence_code": "0",
            "printer_supports_color": "0",
        }
        with patch.object(db, "get_settings", return_value=fake_settings), \
             patch.object(scanner_io.requests, "get", return_value=mock_resp), \
             patch.object(alerts, "send_alert") as mock_tg:
            with self.assertRaises(HTTPException) as ctx:
                totem_app.scan_document(
                    totem_app.ScanReq(mode="XEROX", source="Feeder"),
                    _fake_request(),
                )
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertIn("alimentador superior", ctx.exception.detail)
        mock_tg.assert_not_called()

    def test_adf_jam_cover_mispick_triggers_telegram(self):
        fake_settings = {
            "machine_id": "m1",
            "machine_mode": "ONLINE",
            "printer_ip": "192.168.14.134",
            "allow_flatbed": "0",
            "require_scan_presence_code": "0",
            "printer_supports_color": "0",
        }
        for adf_state in ("ScannerAdfJam", "ScannerAdfCoverOpen", "ScannerAdfMispick"):
            mock_resp = MagicMock(status_code=200, content=_escl_status_xml(adf_state))
            with patch.object(db, "get_settings", return_value=fake_settings), \
                 patch.object(scanner_io.requests, "get", return_value=mock_resp), \
                 patch.object(alerts, "send_alert") as mock_tg:
                with self.assertRaises(HTTPException) as ctx:
                    totem_app.scan_document(
                        totem_app.ScanReq(mode="XEROX", source="Feeder"),
                        _fake_request("10.0.0.9"),
                    )
            self.assertEqual(ctx.exception.status_code, 409)
            mock_tg.assert_called_once()
            self.assertIn(adf_state, mock_tg.call_args.args[0])

    def test_platen_blocked_when_allow_flatbed_false(self):
        fake_settings = {
            "machine_id": "m1",
            "machine_mode": "ONLINE",
            "printer_ip": "192.168.14.134",
            "allow_flatbed": "0",
            "require_scan_presence_code": "0",
            "printer_supports_color": "0",
        }
        with patch.object(db, "get_settings", return_value=fake_settings), \
             patch.object(scanner_io, "scan_from_escl") as mock_scan:
            with self.assertRaises(HTTPException) as ctx:
                totem_app.scan_document(
                    totem_app.ScanReq(mode="XEROX", source="Platen"),
                    _fake_request(),
                )
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("vidro", ctx.exception.detail.lower())
        mock_scan.assert_not_called()

    def test_escl_xml_forces_feeder_when_source_feeder(self):
        xml = scanner_io._build_scan_xml(source="Feeder", color_mode="Grayscale8", dpi=300)
        self.assertIn(b"<pwg:InputSource>Feeder</pwg:InputSource>", xml)
        self.assertIn(b"<scan:XResolution>300</scan:XResolution>", xml)
        self.assertIn(b"<scan:YResolution>300</scan:YResolution>", xml)


class TestStreetUxAndProactiveOps(unittest.TestCase):
    def setUp(self):
        alerts.reset_cooldowns()

    def test_webp_accepted_and_office_rejected(self):
        pdf_tools.validate_upload_filename("foto_whatsapp.webp")
        for bad in ("curriculo.docx", "contrato.doc", "planilha.xlsx", "tabela.xls", "slides.ppt", "deck.pptx"):
            with self.assertRaises(ValueError) as ctx:
                pdf_tools.validate_upload_filename(bad)
            self.assertIn("Salvar como PDF", str(ctx.exception))

        webp_bytes = _make_img_bytes("RGB", (1100, 900), "WEBP")
        with tempfile.TemporaryDirectory() as td:
            dst = Path(td) / "from_webp.pdf"
            pages = pdf_tools.image_to_a4_pdf(webp_bytes, dst, color_mode="color")
            self.assertEqual(pages, 1)
            self.assertTrue(dst.exists() and dst.stat().st_size > 0)

    def test_low_res_flag_below_900px(self):
        small_webp = _make_img_bytes("RGB", (720, 540), "WEBP")
        w, h, warn = pdf_tools.inspect_image_resolution(small_webp)
        self.assertEqual((w, h), (720, 540))
        self.assertIsNotNone(warn)
        self.assertIn("baixa resolução", warn.lower())
        self.assertIn("borrada", warn.lower())

    def test_maintenance_mode_blocks_public_status_and_scan(self):
        fake_settings = {
            "machine_id": "m1",
            "machine_name": "Totem Rua",
            "machine_mode": "ONLINE",
            "maintenance_mode": "1",
            "printer_ip": "192.168.14.134",
            "printer_supports_color": "0",
            "price_first_page": "2.00",
            "price_extra_page": "0.75",
            "price_color_first_page": "3.50",
            "price_color_extra_page": "2.00",
            "price_scan_page": "1.00",
            "support_whatsapp": "5511999998888",
            "allow_flatbed": "0",
            "require_scan_presence_code": "0",
        }
        online_snap = snmp_monitor.PrinterSnapshot(online=True, status="idle", life_count=100, can_accept_job=True)
        with patch.object(db, "get_settings", return_value=fake_settings), \
             patch.dict(totem_app.live_state, {"snapshot": online_snap, "printing_busy": False}):
            st = totem_app.public_status()
            self.assertFalse(st["available"])
            self.assertTrue(st["maintenance_mode"])
            self.assertIn("manutenção", st["reason"].lower())
            self.assertEqual(st["support_whatsapp"], "5511999998888")

            with self.assertRaises(HTTPException) as ctx:
                totem_app.scan_document(totem_app.ScanReq(mode="XEROX", source="Feeder"), _fake_request())
            self.assertEqual(ctx.exception.status_code, 503)

    def test_daily_summary_text_and_19h_trigger(self):
        fake_report = {
            "period": "today",
            "period_label": "Hoje (22/12/2026)",
            "summary": {
                "completed_jobs": 12,
                "billed_pages": 37,
                "gross_revenue": 54.50,
                "revenue_share_pct": 25.0,
                "partner_share": 13.63,
                "net_owner": 40.87,
                "refunded_jobs": 1,
                "refund_error_count": 0,
                "pending_audit_count": 1,
            },
        }
        txt = totem_app.build_daily_summary_text("Totem Tabacaria", fake_report)
        self.assertIn("Totem Tabacaria", txt)
        self.assertIn("37", txt)
        self.assertIn("R$ 54,50", txt)
        self.assertIn("R$ 13,63", txt)
        self.assertIn("Estornos: 1", txt)
        self.assertIn("Erros/Auditoria: 1", txt)

        # Antes das 19h não envia
        with patch.object(alerts, "send_alert") as mock_tg:
            self.assertFalse(totem_app.maybe_send_daily_summary(datetime(2026, 12, 22, 18, 59, 0)))
            mock_tg.assert_not_called()

        # Às 19h envia uma única vez e grava last_daily_summary_date
        saved = {"last_daily_summary_date": "", "machine_name": "Totem Tabacaria"}
        with patch.object(db, "get_settings", side_effect=lambda: dict(saved)), \
             patch.object(db, "update_settings", side_effect=lambda u: saved.update(u)), \
             patch.object(db, "get_financial_report", return_value=fake_report), \
             patch.object(alerts, "send_alert", return_value=True) as mock_tg:
            self.assertTrue(totem_app.maybe_send_daily_summary(datetime(2026, 12, 22, 19, 0, 5)))
            self.assertEqual(saved["last_daily_summary_date"], "2026-12-22")
            # Segunda chamada no mesmo dia não duplica
            self.assertFalse(totem_app.maybe_send_daily_summary(datetime(2026, 12, 22, 19, 15, 0)))
            self.assertEqual(mock_tg.call_count, 1)

    def test_preventive_supply_alert_24h_cooldown(self):
        snap = snmp_monitor.PrinterSnapshot(
            online=True,
            supplies={"Toner preto": 12, "Unid. imagem": 8, "Kit manutenção": 60},
        )
        with patch.object(alerts, "send_alert", return_value=True) as mock_tg:
            totem_app._send_preventive_supply_alerts(snap, threshold=15)
        self.assertEqual(mock_tg.call_count, 2)
        for call in mock_tg.call_args_list:
            self.assertEqual(call.kwargs.get("cooldown_seconds"), 86400)


class TestAuditFixes(unittest.TestCase):
    def setUp(self):
        security.pin_guard.reset()
        security.rate_limiter.reset()

    def test_admin_save_settings_rejects_invalid_numbers(self):
        with patch.object(db, "get_setting", return_value="1234"):
            with self.assertRaises(HTTPException) as ctx:
                totem_app.admin_save_settings(
                    {"price_first_page": "abc"},
                    _fake_request("10.0.0.1"),
                    x_admin_pin="1234",
                )
        self.assertEqual(ctx.exception.status_code, 400)

    def test_admin_retry_refund_only_for_refund_error_and_proportional(self):
        completed_job = {"id": "j1", "status": "COMPLETED", "amount": 10.0, "total_billable_pages": 5, "actual_delta": 5}
        with patch.object(db, "get_setting", return_value="1234"), \
             patch.object(db, "get_job", return_value=completed_job):
            with self.assertRaises(HTTPException) as ctx:
                totem_app.admin_retry_refund("j1", _fake_request("10.0.0.2"), x_admin_pin="1234")
        self.assertEqual(ctx.exception.status_code, 409)

        # 5 págs a R$ 10, 3 saíram -> reenvio deve estornar R$ 4,00 (não R$ 10,00)
        partial_err_job = {
            "id": "j2",
            "status": "REFUND_ERROR",
            "amount": 10.0,
            "total_billable_pages": 5,
            "actual_delta": 3,
            "pix_txid": "tx2",
            "pix_e2e_id": "e2e2",
        }
        fake_res = SimpleNamespace(success=True, message="OK")
        with patch.object(db, "get_setting", return_value="1234"), \
             patch.object(db, "get_settings", return_value={"pix_mode": "MOCK"}), \
             patch.object(db, "get_job", return_value=partial_err_job), \
             patch.object(db, "update_job"), \
             patch.object(db, "update_job_if_status", return_value=True), \
             patch.object(totem_app, "refund_with_retry", return_value=fake_res) as mock_ref:
            out = totem_app.admin_retry_refund("j2", _fake_request("10.0.0.2"), x_admin_pin="1234")
        self.assertTrue(out["ok"])
        self.assertEqual(mock_ref.call_args.kwargs["amount"], 4.00)

    def test_pix_gateway_error_preserves_orig_pdf_for_retry(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_dir = Path(td)
            job_id = "retryorig01"
            orig = tmp_dir / f"{job_id}_orig.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=595, height=842)
            with open(orig, "wb") as f:
                writer.write(f)

            fake_job = {
                "id": job_id,
                "status": "DRAFT",
                "job_type": "SCAN_PDF",
                "orig_pages": 1,
                "page_range": "",
                "total_billable_pages": 1,
                "amount": 1.0,
            }
            fake_settings = {
                "machine_name": "Totem",
                "machine_mode": "ONLINE",
                "maintenance_mode": "0",
                "pix_mode": "MOCK",
                "public_base_url": "",
            }
            broken_gw = MagicMock()
            broken_gw.create_charge.side_effect = RuntimeError("MP 502 temporario")

            with patch.object(totem_app, "TMP_DIR", tmp_dir), \
                 patch.object(db, "get_job", return_value=fake_job), \
                 patch.object(db, "get_settings", return_value=fake_settings), \
                 patch.object(totem_app, "get_pix_gateway", return_value=broken_gw):
                with self.assertRaises(HTTPException) as ctx:
                    totem_app.create_pix_for_job(job_id, _fake_request("10.0.0.3"))
            self.assertEqual(ctx.exception.status_code, 502)
            # O PDF original deve permanecer intacto para o cliente tentar novamente!
            self.assertTrue(orig.exists())
            self.assertFalse((tmp_dir / f"{job_id}_print.pdf").exists())


class TestQrPosterAndPartnerCsv(unittest.TestCase):
    def setUp(self):
        security.pin_guard.reset()

    def test_admin_qr_poster_auth_and_pdf_output(self):
        with patch.object(db, "get_setting", return_value="1234"):
            with self.assertRaises(HTTPException) as ctx:
                totem_app.admin_qr_poster(_fake_request("10.0.1.1"), x_admin_pin="9999")
        self.assertEqual(ctx.exception.status_code, 401)

        fake_settings = {
            "machine_id": "loja_centro",
            "machine_name": "Tabacaria Centro",
            "public_base_url": "https://printfacil.exemplo.com",
            "price_first_page": "2.00",
            "price_extra_page": "0.75",
            "price_color_first_page": "3.50",
            "price_color_extra_page": "2.00",
            "price_scan_page": "1.00",
            "printer_supports_color": "0",
            "admin_pin": "1234",
        }
        with patch.object(db, "get_setting", return_value="1234"), \
             patch.object(db, "get_settings", return_value=fake_settings):
            resp = totem_app.admin_qr_poster(_fake_request("10.0.1.2"), x_admin_pin="1234")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.media_type, "application/pdf")
        self.assertTrue(resp.body.startswith(b"%PDF-"))
        self.assertIn("placa_qr_loja_centro.pdf", resp.headers.get("Content-Disposition", ""))

    def test_partner_export_csv_auth_and_totals(self):
        with patch.object(db, "get_setting", side_effect=lambda k, d="": "0000" if k == "partner_pin" else "1234"):
            with self.assertRaises(HTTPException) as ctx:
                totem_app.partner_export_csv(_fake_request("10.0.2.1"), month="2026-12", x_partner_pin="7777")
        self.assertEqual(ctx.exception.status_code, 401)

        with patch.object(db, "get_setting", side_effect=lambda k, d="": "0000" if k == "partner_pin" else "1234"):
            with self.assertRaises(HTTPException) as ctx_bad:
                totem_app.partner_export_csv(_fake_request("10.0.2.2"), month="2026-13", x_partner_pin="0000")
        self.assertEqual(ctx_bad.exception.status_code, 400)

        with tempfile.TemporaryDirectory() as td:
            tmp_db = Path(td) / "partner_csv.db"
            with patch.object(db, "DB_PATH", tmp_db):
                db.init_db()
                db.update_settings({"partner_pin": "0000", "admin_pin": "1234", "revenue_share_pct": "25.0"})
                db.create_job({
                    "id": "a4f200000001", "machine_id": "m1", "filename": "doc.pdf",
                    "job_type": "PDF", "orig_pages": 2, "page_range": "",
                    "selected_pages": 2, "copies": 1, "duplex": False, "color_mode": "bw",
                    "total_billable_pages": 2, "amount": 10.00, "status": "COMPLETED",
                })
                db.create_job({
                    "id": "b8c100000002", "machine_id": "m1", "filename": "foto.jpg",
                    "job_type": "IMAGE", "orig_pages": 1, "page_range": "",
                    "selected_pages": 1, "copies": 1, "duplex": False, "color_mode": "bw",
                    "total_billable_pages": 1, "amount": 4.00, "status": "REFUNDED",
                })
                db.create_job({
                    "id": "c9d000000003", "machine_id": "m1", "filename": "rascunho.pdf",
                    "job_type": "PDF", "orig_pages": 1, "page_range": "",
                    "selected_pages": 1, "copies": 1, "duplex": False, "color_mode": "bw",
                    "total_billable_pages": 1, "amount": 2.00, "status": "DRAFT",
                })
                with db.get_conn() as conn:
                    conn.execute("UPDATE jobs SET created_at = '2026-12-10 14:30:00'")

                resp = totem_app.partner_export_csv(
                    _fake_request("10.0.2.3"),
                    month="2026-12",
                    x_partner_pin="0000",
                )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp.media_type)
        self.assertTrue(resp.body.startswith(b"\xef\xbb\xbf"))
        text = resp.body.decode("utf-8-sig")
        self.assertIn("Data/Hora;Codigo_Pedido;Tipo;Paginas;Valor_Bruto_BRL;Repasse_Loja_BRL;Status", text)
        self.assertIn("#A4F2", text)
        self.assertIn("#B8C1", text)
        self.assertNotIn("#C9D0", text)
        self.assertIn("TOTAIS;1 concluido(s) / 1 estornado(s);Mes 2026-12;2;10,00;2,50;Repasse 25.0%", text)


if __name__ == "__main__":
    unittest.main()
