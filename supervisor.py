"""Mantém o servidor no ar: reinicia se ele cair OU travar. Usado pelo .bat e pela tarefa do Windows."""
import logging
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from config import PORT
from logger import setup_logging

logger = logging.getLogger("totem.supervisor")
HERE = Path(__file__).resolve().parent
CHECK_EVERY_S = 15
START_GRACE_S = 90
MAX_FAILURES = 4  # ~1 min sem resposta
ALREADY_RUNNING = 3


def healthy(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=8) as resp:
            return resp.status == 200
    except OSError:
        return False


def stop_tree(proc: subprocess.Popen) -> None:
    """Encerra o servidor e o que ele abriu (túnel), para não sobrar processo órfão."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()


def run_once(cmd: list, url: str, check_every: float = CHECK_EVERY_S, grace: float = START_GRACE_S) -> int:
    """Roda até o processo sair. Devolve o código de saída (-1 = travou e foi encerrado)."""
    proc = subprocess.Popen(cmd, cwd=HERE, start_new_session=os.name != "nt")
    started, failures, was_up = time.monotonic(), 0, False
    try:
        while True:
            try:
                return proc.wait(timeout=check_every)
            except subprocess.TimeoutExpired:
                pass
            if healthy(url):
                failures, was_up = 0, True
            elif was_up or time.monotonic() - started > grace:
                failures += 1
                if failures >= MAX_FAILURES:
                    logger.error("Servidor sem resposta: reiniciando")
                    return -1
    finally:
        stop_tree(proc)


def main() -> int:
    # Arquivo próprio: no Windows, dois processos no mesmo log impedem a rotação
    setup_logging(filename="supervisor.log")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # "docker stop"
    extra = [] if "--com-navegador" in sys.argv else ["--sem-navegador"]
    delay = 5
    while True:
        started = time.monotonic()
        code = run_once([sys.executable, "app.py", *extra], f"http://127.0.0.1:{PORT}/health")
        if code == ALREADY_RUNNING:
            return code
        extra = ["--sem-navegador"]
        delay = 5 if time.monotonic() - started > 300 else min(delay * 2, 60)
        logger.warning("Servidor saiu (código %s). Reiniciando em %d s", code, delay)
        time.sleep(delay)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
