from pathlib import Path
from typing import Dict, Any

BASE_DIR = Path(__file__).parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

_PWA_ICONS = [
    {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
    {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
    {"src": "/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
]

CLIENT_MANIFEST_JSON: Dict[str, Any] = {
    "name": "Totem Print — Impressão Expressa",
    "short_name": "Totem Print",
    "description": "Imprima PDFs, fotos, RG/CNH e tire xerox direto do celular via Pix.",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "orientation": "portrait",
    "background_color": "#090b10",
    "theme_color": "#090b10",
    "lang": "pt-BR",
    "categories": ["utilities", "productivity"],
    "icons": _PWA_ICONS,
    "share_target": {
        "action": "/share-target",
        "method": "POST",
        "enctype": "multipart/form-data",
        "params": {
            "title": "title",
            "text": "text",
            "url": "url",
            "files": [
                {
                    "name": "file",
                    "accept": [
                        "application/pdf",
                        "image/*",
                        ".pdf",
                        ".jpg",
                        ".jpeg",
                        ".png",
                        ".webp",
                        ".heic",
                    ],
                }
            ],
        },
    },
}

MANIFEST_JSON: Dict[str, Any] = {
    "name": "Totem Print Técnico",
    "short_name": "Totem Admin",
    "start_url": "/admin",
    "scope": "/",
    "display": "standalone",
    "background_color": "#090b10",
    "theme_color": "#090b10",
    "icons": _PWA_ICONS,
}

PARTNER_MANIFEST_JSON: Dict[str, Any] = {
    "name": "Totem Print Parceiro",
    "short_name": "Meu Totem",
    "start_url": "/parceiro",
    "scope": "/",
    "display": "standalone",
    "background_color": "#090b10",
    "theme_color": "#090b10",
    "icons": _PWA_ICONS,
}

SERVICE_WORKER_JS = r"""const CACHE_NAME = "totem-print-pwa-v1";
const STATIC_ASSETS = [
  "/icon-192.png",
  "/icon-512.png",
  "/icon-maskable-512.png",
  "/apple-touch-icon.png",
];

const OFFLINE_HTML = `<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="theme-color" content="#090b10" />
  <title>Sem conexão — Totem Print</title>
  <style>
    body { margin:0; min-height:100vh; display:grid; place-items:center; padding:24px;
      font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
      background:#090b10; color:#f3f6fc; text-align:center; }
    .box { max-width:340px; background:#12161f; border:1px solid rgba(255,255,255,0.1);
      border-radius:16px; padding:24px; }
    h1 { font-size:1.15rem; margin:0 0 8px; }
    p { font-size:0.88rem; color:#8f9bb3; margin:0 0 18px; line-height:1.45; }
    button { background:#10b981; color:#fff; border:none; border-radius:10px;
      padding:12px 20px; font-weight:700; font-size:0.95rem; cursor:pointer; width:100%; }
  </style>
</head>
<body>
  <div class="box">
    <h1>Você está sem internet</h1>
    <p>Conecte-se ao Wi-Fi ou 4G/5G para enviar documentos ao totem.</p>
    <button onclick="location.reload()">Tentar novamente</button>
  </div>
</body>
</html>`;

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ASSETS)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.pathname.startsWith("/api/") || url.pathname === "/health") {
    return;
  }

  if (STATIC_ASSETS.includes(url.pathname)) {
    event.respondWith(
      caches.match(req).then((hit) => hit || fetch(req).then((res) => {
        const clone = res.clone();
        caches.open(CACHE_NAME).then((c) => c.put(req, clone)).catch(() => {});
        return res;
      }))
    );
    return;
  }

  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req).catch(() =>
        new Response(OFFLINE_HTML, {
          status: 503,
          headers: { "Content-Type": "text/html; charset=utf-8" },
        })
      )
    );
  }
});
"""


def get_asset_version() -> str:
    """Retorna versão baseada no mtime mais recente em static/ para cache-busting (?v=)."""
    if not STATIC_DIR.is_dir():
        return "1"
    mtimes = [
        int(p.stat().st_mtime)
        for p in STATIC_DIR.iterdir()
        if p.is_file()
    ]
    return str(max(mtimes)) if mtimes else "1"


def render_template(filename: str) -> str:
    html = (TEMPLATES_DIR / filename).read_text(encoding="utf-8")
    return html.replace("__ASSET_V__", get_asset_version())


def render_client_html() -> str:
    return render_template("client.html")


def render_admin_html() -> str:
    return render_template("admin.html")


def render_partner_html() -> str:
    return render_template("partner.html")


def render_visor_html() -> str:
    return render_template("visor.html")


# Constantes mantidas para compatibilidade de contrato com importadores e testes
CLIENT_HTML = render_client_html()
ADMIN_HTML = render_admin_html()
PARTNER_HTML = render_partner_html()
VISOR_HTML = render_visor_html()
