import os
import threading
import time
from typing import Dict, Tuple

import requests

import database as db
from logger import get_logger

logger = get_logger(__name__)

_cooldown_lock = threading.Lock()
_last_sent: Dict[str, float] = {}


def _get_telegram_creds() -> Tuple[str, str]:
    s = db.get_settings()
    token = (s.get("telegram_bot_token") or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (s.get("telegram_chat_id") or os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    return token, chat_id


def _post_telegram(token: str, chat_id: str, text: str) -> Tuple[bool, str]:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        resp = requests.post(
            url,
            json={"chat_id": chat_id, "text": text},
            timeout=10,
        )
        if resp.status_code == 200:
            return True, "Alerta Telegram enviado com sucesso."
        return False, f"Telegram recusou ({resp.status_code}): {resp.text[:160]}"
    except Exception as exc:
        # A URL da exceção contém o token do bot
        return False, f"Falha ao contatar Telegram: {str(exc).replace(token, '***')}"


def send_alert_sync(title: str, details: str) -> Tuple[bool, str]:
    """Envia alerta imediato de forma síncrona (usado no botão de teste do /admin)."""
    token, chat_id = _get_telegram_creds()
    if not token or not chat_id:
        return False, "Configure o Bot Token e o Chat ID do Telegram antes de testar."
    machine = db.get_setting("machine_name", "PrintFácil")
    msg = f"[PrintFácil • {machine}]\n{title}\n{details}"
    return _post_telegram(token, chat_id, msg)


def send_alert(
    event_key: str,
    title: str,
    details: str,
    cooldown_seconds: float = 1800.0,
    force: bool = False,
    to_store: bool = False,
) -> bool:
    """Dispara alerta assíncrono no Telegram com anti-spam por event_key.

    to_store: problema que a própria loja resolve; vai para o grupo dela, se houver.
    """
    token, chat_id = _get_telegram_creds()
    if to_store:
        chat_id = db.get_setting("partner_telegram_chat_id", "").strip() or chat_id
    if not token or not chat_id:
        return False

    now = time.monotonic()
    with _cooldown_lock:
        if not force:
            prev = _last_sent.get(event_key)
            if prev is not None and (now - prev) < cooldown_seconds:
                return False
        _last_sent[event_key] = now

    machine = db.get_setting("machine_name", "PrintFácil")
    msg = f"[PrintFácil • {machine}]\n{title}\n{details}"

    def _worker() -> None:
        ok, info = _post_telegram(token, chat_id, msg)
        if not ok:
            logger.warning("Alerta %s não entregue: %s", event_key, info)

    threading.Thread(target=_worker, daemon=True).start()
    return True


def reset_cooldowns() -> None:
    with _cooldown_lock:
        _last_sent.clear()
