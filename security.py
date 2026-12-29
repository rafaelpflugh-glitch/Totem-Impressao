import hashlib
import hmac
import ipaddress
import os
import secrets
import threading
import time
from collections import deque
from typing import Deque, Dict, Tuple

from fastapi import HTTPException, Request


_TRUSTED_PROXIES = {
    p.strip() for p in os.environ.get("TRUSTED_PROXIES", "").split(",") if p.strip()
}


def _is_trusted_proxy(host: str) -> bool:
    """Só o túnel local (Tailscale/cloudflared nesta máquina) ou IPs de TRUSTED_PROXIES."""
    if host in _TRUSTED_PROXIES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _normalize_ip(raw: str) -> str:
    try:
        ip = ipaddress.ip_address(raw.strip())
    except ValueError:
        return ""
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        # Um cliente IPv6 controla o /64 inteiro: agrupa para não burlar os limites
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


def get_client_ip(request: Request) -> str:
    """IP real do cliente, sem confiar em cabeçalhos que o próprio visitante pode forjar.

    X-Forwarded-For só vale se a conexão veio de um proxy confiável, e apenas o último
    endereço (o que o proxy escreveu). Os anteriores são texto livre do visitante.
    """
    peer = str(request.client.host) if request.client and request.client.host else ""
    if _is_trusted_proxy(peer):
        last = (request.headers.get("x-forwarded-for") or "").split(",")[-1]
        real = _normalize_ip(last)
        if real:
            return real
    return _normalize_ip(peer) or peer[:64] or "unknown"


def pins_match(provided: str | None, expected: str) -> bool:
    """Comparação em tempo constante que aceita qualquer texto (sem erro com acentos)."""
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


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
            if len(self._hits) > 5000:
                # Descarta quem está parado há mais de 1 h (evita crescer sem limite)
                self._hits = {k: v for k, v in self._hits.items() if v and v[-1] > now - 3600}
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
            if len(self._fails) > 5000:
                self._fails = {k: v for k, v in self._fails.items() if v and v[-1] > cutoff}
                self._locked_until = {k: t for k, t in self._locked_until.items() if t > now}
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
    return hmac.compare_digest(expected.encode("utf-8"), provided.encode("utf-8"))


rate_limiter = RateLimiter()
pin_guard = PinGuard(max_failures=5, lockout_seconds=900.0)
