import atexit
import os
import re
import shutil
import subprocess
import threading
import time
from typing import Callable, Optional

from logger import get_logger

logger = get_logger(__name__)

TRYCLOUDFLARE_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


def find_cloudflared() -> Optional[str]:
    found = shutil.which("cloudflared")
    if found:
        return found
    candidates = [
        r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
        r"C:\Program Files\cloudflared\cloudflared.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links\cloudflared.exe"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


class QuickTunnelManager:
    def __init__(self, local_port: int, on_url: Callable[[Optional[str]], None]):
        self.local_port = local_port
        self.on_url = on_url
        self.url: Optional[str] = None
        self.status: str = "Desligado"
        self._proc: Optional[subprocess.Popen] = None
        self._stopping = False
        atexit.register(self.stop)

    def start(self) -> None:
        exe = find_cloudflared()
        if not exe:
            self.status = "cloudflared não instalado (apenas Wi-Fi local)"
            return

        self.status = "Conectando túnel 4G..."
        try:
            self._proc = subprocess.Popen(
                [exe, "tunnel", "--no-autoupdate", "--protocol", "http2", "--url", f"http://127.0.0.1:{self.local_port}"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="ignore",
            )
        except OSError as exc:
            self.status = f"Erro ao iniciar túnel: {exc}"
            return

        threading.Thread(target=self._read_output, daemon=True).start()

    def _read_output(self) -> None:
        if not self._proc or not self._proc.stdout:
            return
        for line in self._proc.stdout:
            match = TRYCLOUDFLARE_RE.search(line)
            if match:
                new_url = match.group(0)
                if new_url != self.url:
                    self.url = new_url
                    self.status = "Ativo (HTTPS 4G/5G)"
                    logger.info("Túnel 4G: URL pública pronta: %s", new_url)
                    self.on_url(new_url)

        # O cloudflared encerrou: não deixa o QR apontando para uma URL morta e tenta de novo
        self.url = None
        self.on_url(None)
        if not self._stopping:
            self.status = "Túnel caiu — reconectando..."
            logger.warning("Túnel 4G encerrou; nova tentativa em 15 s")
            time.sleep(15)
            if not self._stopping:
                self.start()

    def stop(self) -> None:
        self._stopping = True
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=3)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass