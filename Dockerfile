FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=America/Sao_Paulo \
    TOTEM_DATA_DIR=/app/data \
    DEBIAN_FRONTEND=noninteractive

# Dependencias de sistema:
# - ghostscript: conversao PDF -> PostScript 600 DPI (printer_io.py)
# - fonts-dejavu-core: fontes para renderizacao de placas/PDFs
# - tzdata: fuso horario America/Sao_Paulo
# - libjpeg62-turbo, zlib1g, libfreetype6: libs basicas de suporte ao Pillow
RUN apt-get update && apt-get install -y --no-install-recommends \
    ghostscript \
    fonts-dejavu-core \
    tzdata \
    libjpeg62-turbo \
    zlib1g \
    libfreetype6 \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
    && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Instala dependencias Python primeiro para aproveitar cache de camadas
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Copia o codigo da aplicacao
COPY . .

# Cria usuario nao-root e garante permissao nos diretorios persistentes
RUN groupadd --gid 1000 printfacil \
    && useradd --uid 1000 --gid printfacil --create-home --home-dir /home/printfacil printfacil \
    && mkdir -p /app/data /app/logs /app/backups \
    && chown -R printfacil:printfacil /app

USER printfacil

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health', timeout=3)" || exit 1

# O supervisor reinicia o servidor se ele cair ou travar
CMD ["python", "supervisor.py"]
