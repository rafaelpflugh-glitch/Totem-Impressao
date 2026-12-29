import logging
import sys
from logging.handlers import RotatingFileHandler

from config import LOGS_DIR

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
LOG_MAX_BYTES = 5 * 1024 * 1024  # 5 MB
LOG_BACKUP_COUNT = 5

_configured = False


def setup_logging(level: int = logging.INFO, filename: str = "totem.log") -> None:
    """Configura logging rotativo em logs/<filename> (5 MB x 5 backups) + console."""
    global _configured
    if _configured:
        return

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOGS_DIR / filename

    formatter = logging.Formatter(LOG_FORMAT)

    file_handler = RotatingFileHandler(
        filename=str(log_file),
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)

    root = logging.getLogger("totem")
    root.setLevel(level)
    root.propagate = False
    if not root.handlers:
        root.addHandler(file_handler)
        root.addHandler(console_handler)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    clean = name if name.startswith("totem.") else f"totem.{name}"
    return logging.getLogger(clean)
