import os
import tempfile
from pathlib import Path

# --- Diretórios padrão ---
BASE_DIR = Path(__file__).resolve().parent
LOGS_DIR = BASE_DIR / "logs"
BACKUPS_DIR = BASE_DIR / "backups"
# Onde fica o totem.db. No Docker aponta para o volume persistente (/app/data).
DATA_DIR = Path(os.environ.get("TOTEM_DATA_DIR") or BASE_DIR)
TEMP_DIR = Path(tempfile.gettempdir()) / "totem_print_jobs"

# --- Servidor ---
PORT = 8080

# --- Limites de upload e processamento ---
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB
MAX_REQUEST_BYTES = 2 * MAX_UPLOAD_BYTES + 1024 * 1024  # RG/CNH envia 2 fotos no mesmo POST
MAX_PDF_PAGES = 50
MAX_PDF_PAGE_DIM_PT = 5000.0  # ~1,76 m: bloqueia PDFs-bomba gigantes
MAX_IMAGE_PIXELS = 45_000_000  # 45 MP
LOW_RES_THRESHOLD_PX = 900
GS_TIMEOUT_SECONDS = 30

# --- Tempos de operação e blindagem ---
POLL_INTERVAL_SECONDS = 1.5
RECOVERABLE_PRINTER_TIMEOUT_S = 90.0  # teto acumulado (tampa/gaveta/papel)
SNMP_POST_IDLE_SETTLE_S = 14.0        # janela para delay do contador SNMP pós-idle
SEND_STALL_TIMEOUT_S = 120.0          # envio sem avançar (cobre a troca de papel com a memória cheia)
SEND_BUFFER_BYTES = 256 * 1024        # o que pode ficar na fila do sistema ao fim do envio
SEND_MAX_S = 900.0                    # teto do envio de uma cópia em conexão lenta
FINAL_CONFIRM_DELAY_SECONDS = 2.0     # releitura final antes de COUNTER_MISMATCH
WARMUP_EXTENSION_S = 45.0             # tolerância extra para warmup/calibração (colorida)
CLEANUP_MIN_MINUTES = 15              # retenção mínima antes de varrer temporários (LGPD)
DAILY_SUMMARY_HOUR = 19               # resumo diário automático às 19h (horário local)
PRINTER_OFFLINE_ALERT_S = 180.0       # alerta Telegram se offline > 3 min
LOW_SUPPLY_THRESHOLD_PCT = 15         # alerta preventivo de toner/unidade de imagem

# --- Conciliação Pix (rede de segurança se o webhook falhar ou o cliente fechar o app) ---
PIX_RECONCILE_INTERVAL_S = 10.0       # consulta pedidos aguardando pagamento
PIX_LATE_CHECK_INTERVAL_S = 60.0      # consulta pedidos expirados recentes
PIX_LATE_FAST_MINUTES = 40            # depois disso, passa a consultar a cada 30 min
PIX_LATE_SLOW_INTERVAL_S = 1800.0
PIX_LATE_WINDOW_MINUTES = 24 * 60     # por quanto tempo procurar pagamento atrasado
MP_MIN_EXPIRATION_MINUTES = 30        # mínimo aceito pelo Mercado Pago para Pix

# --- Anti-abuso ---
RETAINED_IDLE_CONFIRM_S = 60.0        # impressora pronta e parada por este tempo = fila vazia
CIRCUIT_BREAKER_FAILURES = 3          # falhas físicas seguidas que pausam o totem
CIRCUIT_BREAKER_WINDOW_MINUTES = 120
MAX_TMP_BYTES = 2 * 1024 * 1024 * 1024  # teto de disco para arquivos temporários (2 GB)
MAX_PARALLEL_CONVERSIONS = 2          # fotos grandes usam muita memória
BACKUPS_TO_KEEP = 14

# --- Autonomia (o totem fica no cliente: tudo que der se resolve sem visita) ---
RETAINED_RESET_AFTER_MINUTES = 10     # reinicia a impressora pela rede, se configurado
RETAINED_MAX_MINUTES = 120            # sem solução até aqui: devolve o dinheiro do cliente
REFUND_RETRY_MINUTES = (1, 5, 15, 30, 60)  # depois repete a cada 60 min
REFUND_RETRY_MAX_ATTEMPTS = 75          # ~3 dias; conta tentativas, não relógio, para resistir a um feriado sem energia
REFUND_ALERT_ATTEMPT = 4              # só chama o técnico se persistir
BREAKER_COOLDOWN_MINUTES = (15, 60, 240)   # pausa cresce a cada recaída em 24 h
BLOCKED_ALERT_AFTER_S = 120.0         # papel/tampa/atolamento parado: avisa a loja
PRINTER_SEARCH_INTERVAL_S = 600.0     # impressora mudou de IP: procura na rede
HEARTBEAT_INTERVAL_S = 300.0
HEALTH_STALE_S = 600.0                # laço interno travado: o supervisor reinicia
