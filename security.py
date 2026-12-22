import hashlib
import hmac
import secrets
import threading
import time
from collections import deque
from typing import Deque, Dict, Tuple

from fastapi import HTTPException, Request


def get_client_ip(request: Request) -> str:
    """Extrai o IP real do cliente considerando Tailscale Funnel / Cloudflare / proxy."""
    for hdr in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip"):
        val = (request.headers.get(hdr) or "").strip()
        if val:
            return val.split(",")[0].strip()[:64]
    if request.client and request.client.host:
        return str(request.client.host)[:64]
    return "unknown"


class RateLimiter:
    """Limitador sliding-window por (bucket, ip) para barrar spam e DoS de disco/fila."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: Dict[Tuple[str, str], Deque[float]] = {}

    def check_or_raise(
        self,
        bucket: str,
        client_ip: str,
        max_calls: int,
        window_seconds: float,
        message: str = "Muitas tentativas em sequência. Aguarde alguns instantes.",
    ) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        key = (bucket, client_ip)
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                q = deque()
                self._hits[key] = q
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= max_calls:
                raise HTTPException(status_code=429, detail=message)
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


class PinGuard:
    """Proteção contra força bruta nos PINs de /admin e /parceiro."""

    def __init__(self, max_failures: int = 5, lockout_seconds: float = 900.0) -> None:
        self.max_failures = max_failures
        self.lockout_seconds = lockout_seconds
        self._lock = threading.Lock()
        self._fails: Dict[Tuple[str, str], Deque[float]] = {}
        self._locked_until: Dict[Tuple[str, str], float] = {}

    def assert_not_locked(self, scope: str, client_ip: str) -> None:
        now = time.monotonic()
        key = (scope, client_ip)
        with self._lock:
            until = self._locked_until.get(key, 0.0)
            if until > now:
                mins = max(1, int((until - now + 59) // 60))
                raise HTTPException(
                    status_code=429,
                    detail=f"Muitas tentativas de PIN incorreto. Aguarde {mins} min.",
                )

    def record_failure(self, scope: str, client_ip: str) -> bool:
        """Registra falha e retorna True se o IP acabou de ser bloqueado."""
        now = time.monotonic()
        cutoff = now - self.lockout_seconds
        key = (scope, client_ip)
        with self._lock:
            q = self._fails.get(key)
            if q is None:
                q = deque()
                self._fails[key] = q
            while q and q[0] < cutoff:
                q.popleft()
            q.append(now)
            if len(q) >= self.max_failures:
                self._locked_until[key] = now + self.lockout_seconds
                q.clear()
                return True
            return False

    def record_success(self, scope: str, client_ip: str) -> None:
        key = (scope, client_ip)
        with self._lock:
            self._fails.pop(key, None)
            self._locked_until.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._fails.clear()
            self._locked_until.clear()


PRESENCE_STEP_SECONDS = 180  # código muda a cada 3 minutos


def _code_for_window(secret: str, window: int) -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        str(window).encode("ascii"),
        hashlib.sha256,
    ).digest()
    num = int.from_bytes(digest[:4], "big") % 10000
    return f"{num:04d}"


def current_presence_code(secret: str, now_ts: float | None = None) -> Tuple[str, int]:
    """Retorna (codigo_4_digitos, segundos_restantes) para presença física no totem."""
    ts = time.time() if now_ts is None else now_ts
    window = int(ts // PRESENCE_STEP_SECONDS)
    remaining = int(PRESENCE_STEP_SECONDS - (ts % PRESENCE_STEP_SECONDS))
    return _code_for_window(secret, window), max(1, remaining)


def verify_presence_code(secret: str, candidate: str, now_ts: float | None = None) -> bool:
    """Aceita a janela atual e a imediatamente anterior (evita falha na virada do relógio)."""
    clean = (candidate or "").strip()
    if len(clean) != 4 or not clean.isdigit():
        return False
    ts = time.time() if now_ts is None else now_ts
    window = int(ts // PRESENCE_STEP_SECONDS)
    for w in (window, window - 1):
        if hmac.compare_digest(_code_for_window(secret, w), clean):
            return True
    return False


def new_download_token() -> str:
    return secrets.token_urlsafe(24)


def verify_download_token(expected: str, provided: str) -> bool:
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected, provided)


rate_limiter = RateLimiter()
pin_guard = PinGuard(max_failures=5, lockout_seconds=900.0)
