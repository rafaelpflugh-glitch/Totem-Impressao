from contextlib import contextmanager
import secrets
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from config import DATA_DIR

DB_PATH = DATA_DIR / "totem.db"

DEFAULT_SETTINGS: Dict[str, str] = {
    "machine_id": "tabacaria_01",
    "machine_name": "Totem Tabacaria",
    "printer_ip": "192.168.14.134",
    "snmp_community": "public",
    "print_protocol": "ipp",
    "duplex_counter_mode": "per_face",
    "printer_supports_color": "0",
    "price_first_page": "1.50",
    "price_extra_page": "0.75",
    "price_color_first_page": "3.50",
    "price_color_extra_page": "2.00",
    "price_scan_page": "0.50",
    "revenue_share_pct": "20.0",
    "admin_pin": "1234",
    "partner_pin": "0000",                   # PIN exclusivo do portal /parceiro
    "pix_mode": "MOCK",                      # MOCK | MERCADO_PAGO | INTER_PJ
    "mp_access_token": "",
    "mp_payer_email": "cliente@totemprint.local",
    "inter_client_id": "",
    "inter_client_secret": "",
    "inter_pix_key": "",
    "inter_cert_path": "certs/inter.crt",
    "inter_key_path": "certs/inter.key",
    "public_base_url": "",
    "keep_awake_enabled": "0",
    "machine_mode": "ONLINE",
    "maintenance_mode": "0",
    "support_whatsapp": "",
    "last_audited_counter": "",
    "last_daily_summary_date": "",
    "require_scan_presence_code": "0",
    "allow_flatbed": "0",
    "presence_secret": "",
    "pix_expire_minutes": "10",
    "max_pages_per_order": "100",
    "max_ink_coverage_pct": "75",            # 0 = desligado
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "partner_telegram_chat_id": "",          # avisos simples para a loja (papel, tampa)
    "heartbeat_url": "",                     # monitor externo que avisa se o totem sumir
    "snmp_write_community": "",              # vazio = não reinicia a impressora pela rede
    "printer_serial": "",
}


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                machine_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                filename TEXT NOT NULL,
                job_type TEXT NOT NULL,
                orig_pages INTEGER NOT NULL,
                page_range TEXT NOT NULL,
                selected_pages INTEGER NOT NULL,
                copies INTEGER NOT NULL,
                duplex INTEGER NOT NULL,
                color_mode TEXT DEFAULT 'bw',
                total_billable_pages INTEGER NOT NULL,
                amount REAL NOT NULL,
                status TEXT NOT NULL,
                pix_txid TEXT,
                pix_e2e_id TEXT DEFAULT '',
                pix_code TEXT,
                download_token TEXT DEFAULT '',
                count_before INTEGER,
                count_after INTEGER,
                actual_delta INTEGER DEFAULT 0,
                message TEXT DEFAULT '',
                pix_mode TEXT DEFAULT '',
                refund_amount REAL,
                sent_at TEXT,
                refund_attempts INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS maintenance_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                machine_id TEXT NOT NULL,
                reason TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                start_counter INTEGER,
                end_counter INTEGER,
                delta_pages INTEGER DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS counter_audits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                machine_id TEXT NOT NULL,
                detected_at TEXT NOT NULL,
                event_type TEXT NOT NULL,
                prev_counter INTEGER NOT NULL,
                new_counter INTEGER NOT NULL,
                delta_pages INTEGER NOT NULL,
                note TEXT DEFAULT ''
            );
            """
        )

        cols = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        if "pix_e2e_id" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN pix_e2e_id TEXT DEFAULT ''")
        if "color_mode" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN color_mode TEXT DEFAULT 'bw'")
        if "download_token" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN download_token TEXT DEFAULT ''")

        if "pix_mode" not in cols:
            # Gateway que criou a cobrança: estorno e consulta usam sempre o mesmo
            conn.execute("ALTER TABLE jobs ADD COLUMN pix_mode TEXT DEFAULT ''")
            conn.execute("UPDATE jobs SET pix_mode = 'MOCK' WHERE pix_txid LIKE 'MOCK%'")
        if "refund_amount" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN refund_amount REAL")
        if "sent_at" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN sent_at TEXT")
        if "refund_attempts" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN refund_attempts INTEGER DEFAULT 0")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, updated_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_txid ON jobs(pix_txid)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at)")

        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
            )
        row_sec = conn.execute("SELECT value FROM settings WHERE key = 'presence_secret'").fetchone()
        if not row_sec or not str(row_sec["value"]).strip():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('presence_secret', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (secrets.token_hex(16),),
            )


def get_settings() -> Dict[str, str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    data = dict(DEFAULT_SETTINGS)
    for r in rows:
        data[r["key"]] = r["value"]
    return data


def get_setting(key: str, default: str = "") -> str:
    return get_settings().get(key, default)


def update_settings(updates: Dict[str, Any]) -> None:
    with get_conn() as conn:
        for k, v in updates.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (k, str(v)),
            )


def create_job(job: Dict[str, Any]) -> None:
    ts = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO jobs (
                id, machine_id, created_at, updated_at, filename, job_type,
                orig_pages, page_range, selected_pages, copies, duplex, color_mode,
                total_billable_pages, amount, status, download_token, message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job["id"],
                job["machine_id"],
                ts,
                ts,
                job["filename"],
                job["job_type"],
                job["orig_pages"],
                job["page_range"],
                job["selected_pages"],
                job["copies"],
                1 if job["duplex"] else 0,
                job.get("color_mode", "bw"),
                job["total_billable_pages"],
                job["amount"],
                job["status"],
                job.get("download_token", ""),
                job.get("message", ""),
            ),
        )


def recover_stuck_jobs() -> int:
    """Encaminha pedidos interrompidos por queda do processo, sem depender de ninguém.

    Já enviado à impressora: RETAINED, o contador decide.
    Pago e nunca enviado, ou estorno pela metade: REFUND_ERROR, a repetição automática devolve.
    """
    with get_conn() as conn:
        sent = conn.execute(
            """
            UPDATE jobs SET status = 'RETAINED', updated_at = ?,
                message = 'Servidor reiniciado durante a impressão — conferindo pelo contador.'
            WHERE status = 'PRINTING' AND sent_at IS NOT NULL AND count_before IS NOT NULL
            """,
            (now_iso(),),
        )
        refund = conn.execute(
            """
            UPDATE jobs SET status = 'REFUND_ERROR', updated_at = ?,
                message = message || ' | Servidor reiniciado — devolução automática na fila.'
            WHERE status IN ('PAID', 'PRINTING', 'LATE_PAYMENT_REFUND', 'REFUNDING')
            """,
            (now_iso(),),
        )
        return int(sent.rowcount or 0) + int(refund.rowcount or 0)


def get_pix_expire_minutes() -> int:
    try:
        return max(2, int(get_setting("pix_expire_minutes", "10") or 10))
    except ValueError:
        return 10


def get_job(job_id: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(row) if row else None


def get_job_by_txid(txid: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE pix_txid = ?", (str(txid),)).fetchone()
    return dict(row) if row else None


def claim_job_paid(job_id: str, message: str, e2e_id: str = "") -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE jobs
            SET status = 'PAID', updated_at = ?, message = ?,
                pix_e2e_id = CASE WHEN ? != '' THEN ? ELSE pix_e2e_id END
            WHERE id = ? AND status = 'AWAITING_PAYMENT'
            """,
            (now_iso(), message, e2e_id, e2e_id, job_id),
        )
        return cur.rowcount == 1


def expire_stale_awaiting_jobs(expire_minutes: int = 10) -> List[str]:
    """Expira pedidos AWAITING_PAYMENT antigos para evitar impressão após limpeza do arquivo."""
    mins = max(2, int(expire_minutes or 10))
    cutoff = (datetime.now() - timedelta(minutes=mins)).strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id FROM jobs WHERE status = 'AWAITING_PAYMENT' AND updated_at < ?",
            (cutoff,),
        ).fetchall()
        ids = [str(r["id"]) for r in rows]
        if ids:
            now_s = now_iso()
            for jid in ids:
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'EXPIRED', updated_at = ?,
                        message = 'Pix expirado por tempo limite.'
                    WHERE id = ? AND status = 'AWAITING_PAYMENT'
                    """,
                    (now_s, jid),
                )
        return ids


def expire_job(job_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE jobs
            SET status = 'EXPIRED', updated_at = ?, message = 'Pix expirado por tempo limite.'
            WHERE id = ? AND status = 'AWAITING_PAYMENT'
            """,
            (now_iso(), job_id),
        )
        return cur.rowcount == 1


def get_jobs_by_status(status: str, updated_within_minutes: Optional[int] = None) -> List[Dict[str, Any]]:
    sql, params = "SELECT * FROM jobs WHERE status = ?", [status]
    if updated_within_minutes is not None:
        cutoff = datetime.now() - timedelta(minutes=updated_within_minutes)
        sql += " AND updated_at >= ?"
        params.append(cutoff.strftime("%Y-%m-%d %H:%M:%S"))
    with get_conn() as conn:
        rows = conn.execute(sql + " ORDER BY updated_at", params).fetchall()
    return [dict(r) for r in rows]


def claim_late_payment_refund(job_id: str, message: str, e2e_id: str = "") -> bool:
    """Trava atomicamente um job EXPIRED para disparo único de estorno por pagamento atrasado."""
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE jobs
            SET status = 'LATE_PAYMENT_REFUND', updated_at = ?, message = ?,
                pix_e2e_id = CASE WHEN ? != '' THEN ? ELSE pix_e2e_id END
            WHERE id = ? AND status = 'EXPIRED'
            """,
            (now_iso(), message, e2e_id, e2e_id, job_id),
        )
        return cur.rowcount == 1


def update_job(job_id: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = now_iso()
    cols = ", ".join(f"{k} = ?" for k in fields.keys())
    vals = list(fields.values()) + [job_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", vals)


def update_job_if_status(job_id: str, expected_status: str, **fields: Any) -> bool:
    """UPDATE condicional: só grava se o pedido ainda estiver no status esperado."""
    fields["updated_at"] = now_iso()
    cols = ", ".join(f"{k} = ?" for k in fields)
    with get_conn() as conn:
        cur = conn.execute(
            f"UPDATE jobs SET {cols} WHERE id = ? AND status = ?",
            [*fields.values(), job_id, expected_status],
        )
        return cur.rowcount == 1


def count_recent_print_failures(window_minutes: int, limit: int) -> int:
    """Falhas físicas seguidas (sem nenhum sucesso no meio) desde a última manutenção."""
    cutoff = (datetime.now() - timedelta(minutes=window_minutes)).strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        row = conn.execute("SELECT MAX(ended_at) AS t FROM maintenance_logs WHERE reason != 'PAGINA_TESTE'").fetchone()
        rows = conn.execute(
            """
            SELECT status FROM jobs
            WHERE sent_at IS NOT NULL AND sent_at > ?
              AND status IN ('COMPLETED', 'REFUNDED', 'REFUNDING', 'REFUND_ERROR', 'RETAINED', 'PENDING_AUDIT')
            ORDER BY sent_at DESC, rowid DESC LIMIT ?
            """,
            (max(cutoff, row["t"] or ""), limit),
        ).fetchall()
    failures = 0
    for r in rows:
        if r["status"] == "COMPLETED":
            break
        failures += 1
    return failures


def count_breaker_trips(hours: int = 24) -> int:
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM maintenance_logs WHERE reason = 'FALHAS_SEGUIDAS' AND started_at >= ?",
                (cutoff,),
            ).fetchone()[0]
        )


def backup_to(path: Path) -> None:
    """Cópia íntegra do banco mesmo com o sistema em uso."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    dst = sqlite3.connect(tmp)
    try:
        with get_conn() as src:
            src.backup(dst)
    finally:
        dst.close()
    tmp.replace(path)


def job_retained_amount(job: Dict[str, Any]) -> float:
    """Valor que ficou com o totem depois do estorno (0 se foi devolvido por inteiro)."""
    amount = float(job.get("amount") or 0.0)
    if job.get("status") == "COMPLETED":
        return round(amount, 2)
    if job.get("status") == "REFUNDED" and job.get("refund_amount") is not None:
        return round(max(0.0, amount - float(job["refund_amount"])), 2)
    return 0.0


def job_billed_pages(job: Dict[str, Any]) -> int:
    pages = int(job.get("total_billable_pages") or 0)
    if job.get("status") == "COMPLETED":
        return pages
    amount = float(job.get("amount") or 0.0)
    if amount <= 0:
        return 0
    return round(pages * job_retained_amount(job) / amount)


def _live_filter() -> str:
    """Com gateway real ativo, pedidos simulados (MOCK) não entram no fechamento."""
    if get_setting("pix_mode", "MOCK").upper() == "MOCK":
        return "1 = 1"
    return "COALESCE(pix_mode, '') != 'MOCK'"


def get_active_maintenance() -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM maintenance_logs WHERE active = 1 ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return dict(row) if row else None


def start_maintenance(machine_id: str, reason: str, start_counter: Optional[int]) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO maintenance_logs (machine_id, reason, started_at, start_counter, active)
            VALUES (?, ?, ?, ?, 1)
            """,
            (machine_id, reason, now_iso(), start_counter),
        )
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('machine_mode', 'MAINTENANCE') "
            "ON CONFLICT(key) DO UPDATE SET value='MAINTENANCE'"
        )
        return int(cur.lastrowid)


def finish_maintenance(log_id: int, end_counter: Optional[int]) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT start_counter FROM maintenance_logs WHERE id = ?", (log_id,)
        ).fetchone()
        start_c = row["start_counter"] if row else None
        delta = 0
        if start_c is not None and end_counter is not None and end_counter >= start_c:
            delta = end_counter - start_c

        conn.execute(
            """
            UPDATE maintenance_logs
            SET ended_at = ?, end_counter = ?, delta_pages = ?, active = 0
            WHERE id = ?
            """,
            (now_iso(), end_counter, delta, log_id),
        )
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('machine_mode', 'ONLINE') "
            "ON CONFLICT(key) DO UPDATE SET value='ONLINE'"
        )
        if end_counter is not None:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('last_audited_counter', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(end_counter),),
            )
        return delta


def log_instant_maintenance(
    machine_id: str,
    reason: str,
    start_counter: Optional[int],
    end_counter: Optional[int],
) -> int:
    """Registra página de teste como manutenção sem gerar cobrança nem falso desvio."""
    ts = now_iso()
    delta = 0
    if start_counter is not None and end_counter is not None and end_counter >= start_counter:
        delta = end_counter - start_counter

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO maintenance_logs
            (machine_id, reason, started_at, ended_at, start_counter, end_counter, delta_pages, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (machine_id, reason, ts, ts, start_counter, end_counter, delta),
        )
        if end_counter is not None:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('last_audited_counter', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(end_counter),),
            )
    return delta


def log_counter_deviation(
    machine_id: str, prev_counter: int, new_counter: int, note: str = ""
) -> None:
    delta = new_counter - prev_counter
    if delta <= 0:
        return
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO counter_audits
            (machine_id, detected_at, event_type, prev_counter, new_counter, delta_pages, note)
            VALUES (?, ?, 'DESVIO_CONTADOR', ?, ?, ?, ?)
            """,
            (machine_id, now_iso(), prev_counter, new_counter, delta, note),
        )


def _period_bounds(period: str) -> Tuple[str, Optional[str], Optional[str], str]:
    now = datetime.now()
    p = (period or "month").lower()

    if p == "today":
        start = now.strftime("%Y-%m-%d 00:00:00")
        end = now.strftime("%Y-%m-%d 23:59:59")
        return "today", start, end, f"Hoje ({now.strftime('%d/%m/%Y')})"

    if p == "prev_month":
        first_this = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        last_prev = first_this - timedelta(seconds=1)
        first_prev = last_prev.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return (
            "prev_month",
            first_prev.strftime("%Y-%m-%d %H:%M:%S"),
            last_prev.strftime("%Y-%m-%d %H:%M:%S"),
            f"Mês Passado ({first_prev.strftime('%m/%Y')})",
        )

    if p == "all":
        return "all", None, None, "Todo o Histórico"

    # Padrão: mês atual
    first_this = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return (
        "month",
        first_this.strftime("%Y-%m-%d %H:%M:%S"),
        now.strftime("%Y-%m-%d 23:59:59"),
        f"Este Mês ({now.strftime('%m/%Y')})",
    )


def get_jobs_for_export(period: str = "month") -> List[Dict[str, Any]]:
    live = _live_filter()
    _, start, end, _ = _period_bounds(period)
    with get_conn() as conn:
        if start and end:
            rows = conn.execute(
                f"SELECT * FROM jobs WHERE {live} AND created_at BETWEEN ? AND ? ORDER BY created_at DESC",
                (start, end),
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT * FROM jobs WHERE {live} ORDER BY created_at DESC"
            ).fetchall()
    return [dict(r) for r in rows]


def get_jobs_for_month(month: str) -> List[Dict[str, Any]]:
    """Retorna pedidos concluídos/estornados de um mês específico (YYYY-MM) em ordem cronológica."""
    year_s, mon_s = month.split("-")
    year, mon = int(year_s), int(mon_s)
    start_dt = datetime(year, mon, 1, 0, 0, 0)
    if mon == 12:
        next_month = datetime(year + 1, 1, 1, 0, 0, 0)
    else:
        next_month = datetime(year, mon + 1, 1, 0, 0, 0)
    end_dt = next_month - timedelta(seconds=1)
    start_str = start_dt.strftime("%Y-%m-%d %H:%M:%S")
    end_str = end_dt.strftime("%Y-%m-%d %H:%M:%S")
    live = _live_filter()
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT * FROM jobs
            WHERE created_at BETWEEN ? AND ?
              AND status IN ('COMPLETED', 'REFUNDED')
              AND {live}
            ORDER BY created_at ASC
            """,
            (start_str, end_str),
        ).fetchall()
    return [dict(r) for r in rows]


def get_financial_report(period: str = "month") -> Dict[str, Any]:
    s = get_settings()
    share_pct = float(s.get("revenue_share_pct", "20.0") or 20.0)
    p_key, start, end, label = _period_bounds(period)
    live = _live_filter()

    def _where(col: str, extra: str = "") -> Tuple[str, Tuple[Any, ...]]:
        clauses = []
        params: List[Any] = []
        if extra:
            clauses.append(extra)
        if start and end:
            clauses.append(f"{col} BETWEEN ? AND ?")
            params.extend([start, end])
        sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        return sql, tuple(params)

    with get_conn() as conn:
        w_done, p_done = _where("created_at", f"status IN ('COMPLETED', 'REFUNDED') AND {live}")
        closed = [
            dict(r)
            for r in conn.execute(
                "SELECT status, amount, refund_amount, total_billable_pages "
                f"FROM jobs {w_done}",
                p_done,
            ).fetchall()
        ]
        completed = [j for j in closed if j["status"] == "COMPLETED"]
        refunded = [j for j in closed if j["status"] == "REFUNDED"]

        ref_err = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM jobs WHERE status = 'REFUND_ERROR' AND {live}"
        ).fetchone()

        pending_aud = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM jobs WHERE status IN ('PENDING_AUDIT', 'RETAINED') AND {live}"
        ).fetchone()

        w_m, p_m = _where("started_at", "active = 0")
        maint = conn.execute(
            f"SELECT COALESCE(SUM(delta_pages), 0) AS pages FROM maintenance_logs {w_m}",
            p_m,
        ).fetchone()

        w_d, p_d = _where("detected_at", "event_type = 'DESVIO_CONTADOR'")
        dev = conn.execute(
            f"SELECT COALESCE(SUM(delta_pages), 0) AS pages FROM counter_audits {w_d}",
            p_d,
        ).fetchone()

        w_rj, p_rj = _where("created_at", live)
        recent_jobs = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM jobs {w_rj} ORDER BY created_at DESC LIMIT 40",
                p_rj,
            ).fetchall()
        ]

        w_rm, p_rm = _where("started_at")
        recent_maint = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM maintenance_logs {w_rm} ORDER BY id DESC LIMIT 15",
                p_rm,
            ).fetchall()
        ]

        w_rd, p_rd = _where("detected_at")
        recent_dev = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM counter_audits {w_rd} ORDER BY id DESC LIMIT 20",
                p_rd,
            ).fetchall()
        ]

    # Estorno parcial: as folhas que saíram continuam contando como receita
    gross = round(sum(job_retained_amount(j) for j in closed), 2)
    partner_share = round(gross * (share_pct / 100.0), 2)
    net_owner = round(gross - partner_share, 2)

    return {
        "period": p_key,
        "period_label": label,
        "summary": {
            "completed_jobs": len(completed),
            "billed_pages": sum(job_billed_pages(j) for j in closed),
            "gross_revenue": gross,
            "revenue_share_pct": share_pct,
            "partner_share": partner_share,
            "net_owner": net_owner,
            "refunded_jobs": len(refunded),
            "refunded_amount": round(
                sum(float(j["amount"]) - job_retained_amount(j) for j in refunded), 2
            ),
            "refund_error_count": int(ref_err["cnt"]),
            "pending_audit_count": int(pending_aud["cnt"]),
            "maintenance_pages": int(maint["pages"]),
            "deviation_pages": int(dev["pages"]),
        },
        "recent_jobs": recent_jobs,
        "recent_maintenance": recent_maint,
        "recent_deviations": recent_dev,
    }