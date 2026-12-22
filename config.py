import tempfile
from pathlib import Path

# --- Diretórios padrão ---
BASE_DIR = Path(__file__).resolve().parent
LOGS_DIR = BASE_DIR / "logs"
BACKUPS_DIR = BASE_DIR / "backups"
TEMP_DIR = Path(tempfile.gettempdir()) / "totem_print_jobs"

# --- Servidor ---
PORT = 8080

# --- Limites de upload e processamento ---
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB
MAX_PDF_PAGES = 50
MAX_PDF_PAGE_DIM_PT = 5000.0  # ~1,76 m: bloqueia PDFs-bomba gigantes
MAX_IMAGE_PIXELS = 45_000_000  # 45 MP
LOW_RES_THRESHOLD_PX = 900
GS_TIMEOUT_SECONDS = 30

# --- Tempos de operação e blindagem ---
POLL_INTERVAL_SECONDS = 1.5
RECOVERABLE_PRINTER_TIMEOUT_S = 90.0  # teto acumulado (tampa/gaveta/papel)
SNMP_POST_IDLE_SETTLE_S = 14.0        # janela para delay do contador SNMP pós-idle
FINAL_CONFIRM_DELAY_SECONDS = 2.0     # releitura final antes de COUNTER_MISMATCH
WARMUP_EXTENSION_S = 45.0             # tolerância extra para warmup/calibração (colorida)
CLEANUP_MIN_MINUTES = 15              # retenção mínima antes de varrer temporários (LGPD)
DAILY_SUMMARY_HOUR = 19               # resumo diário automático às 19h (horário local)
PRINTER_OFFLINE_ALERT_S = 180.0       # alerta Telegram se offline > 3 min
LOW_SUPPLY_THRESHOLD_PCT = 15         # alerta preventivo de toner/unidade de imagem
