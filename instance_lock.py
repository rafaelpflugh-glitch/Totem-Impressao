"""Garante um único servidor por banco de dados."""
import os
from typing import IO

from config import DATA_DIR


class AlreadyRunning(RuntimeError):
    pass


def acquire_instance_lock() -> IO[str]:
    """Trava liberada pelo sistema operacional mesmo se o processo morrer."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handle = open(DATA_DIR / "totem.lock", "a+")
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise AlreadyRunning("O PrintFácil já está aberto neste computador.") from exc
    return handle
