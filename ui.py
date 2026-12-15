MANIFEST_JSON = {
    "name": "Totem Print Técnico",
    "short_name": "Totem Admin",
    "start_url": "/admin",
    "display": "standalone",
    "background_color": "#090b10",
    "theme_color": "#090b10",
    "icons": [],
}

PARTNER_MANIFEST_JSON = {
    "name": "Totem Print Parceiro",
    "short_name": "Meu Totem",
    "start_url": "/parceiro",
    "display": "standalone",
    "background_color": "#090b10",
    "theme_color": "#090b10",
    "icons": [],
}

CLIENT_HTML = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no" />
  <meta name="theme-color" content="#090b10" />
  <title>Impressão Expressa</title>
  <style>
    :root {
      --bg: #090b10;
      --card: #12161f;
      --surface: #181e2a;
      --border: rgba(255, 255, 255, 0.08);
      --border-strong: rgba(255, 255, 255, 0.16);
      --text: #f3f6fc;
      --muted: #8f9bb3;
      --accent: #3b82f6;
      --accent-soft: rgba(59, 130, 246, 0.14);
      --green: #10b981;
      --green-hover: #059669;
      --green-soft: rgba(16, 185, 129, 0.14);
      --amber: #f59e0b;
      --amber-soft: rgba(245, 158, 11, 0.14);
      --red: #ef4444;
      --red-soft: rgba(239, 68, 68, 0.14);
      --radius: 16px;
    }

    * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }

    body {
      margin: 0;
      min-height: 100vh;
      padding: 18px 14px 32px;
      font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at top center, #141c2f 0%, var(--bg) 55%);
      color: var(--text);
      line-height: 1.45;
    }

    .wrap { max-width: 460px; margin: 0 auto; display: grid; gap: 14px; }

    .brand { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 4px 2px; }
    .brand-left { display: flex; align-items: center; gap: 11px; }
    .logo {
      width: 40px; height: 40px; border-radius: 12px;
      background: linear-gradient(135deg, #2563eb, #10b981);
      display: grid; place-items: center; flex-shrink: 0;
      box-shadow: 0 6px 18px rgba(37, 99, 235, 0.25);
    }
    h1 { margin: 0; font-size: 1.15rem; font-weight: 700; letter-spacing: -0.02em; }
    .sub { font-size: 0.78rem; color: var(--muted); margin-top: 2px; }

    .pill {
      display: inline-flex; align-items: center; gap: 6px;
      padding: 5px 11px; border-radius: 999px;
      font-size: 0.75rem; font-weight: 700; white-space: nowrap;
    }
    .pill .dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
    .pill.ok { background: var(--green-soft); color: #34d399; }
    .pill.err { background: var(--red-soft); color: #f87171; }
    .pill.warn { background: var(--amber-soft); color: #fbbf24; }

    .stepper { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; padding: 2px; }
    .st-item { text-align: center; font-size: 0.72rem; font-weight: 600; color: var(--muted); padding-top: 8px; position: relative; }
    .st-item::before {
      content: ""; position: absolute; top: 0; left: 0; right: 0; height: 3px;
      border-radius: 999px; background: rgba(255, 255, 255, 0.1); transition: background 0.25s;
    }
    .st-item.active { color: var(--text); }
    .st-item.active::before { background: var(--accent); }
    .st-item.done { color: #34d399; }
    .st-item.done::before { background: var(--green); }

    .card {
      background: var(--card); border: 1px solid var(--border);
      border-radius: var(--radius); padding: 18px;
      box-shadow: 0 12px 32px rgba(0, 0, 0, 0.35);
    }

    .service-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-bottom: 16px; }
    .srv-btn {
      background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
      padding: 12px 6px; color: var(--muted);
      display: flex; flex-direction: column; align-items: center; gap: 6px;
      font-size: 0.77rem; font-weight: 600; cursor: pointer; transition: all 0.18s ease;
    }
    .srv-btn svg { opacity: 0.75; }
    .srv-btn.active { background: var(--accent-soft); border-color: var(--accent); color: #fff; }
    .srv-btn.active svg { opacity: 1; color: #60a5fa; }

    .dropzone {
      position: relative; display: flex; flex-direction: column; align-items: center; justify-content: center;
      text-align: center; gap: 8px; padding: 26px 16px;
      border: 1.5px dashed var(--border-strong); border-radius: 14px;
      background: rgba(255, 255, 255, 0.02); cursor: pointer;
      transition: border-color 0.2s, background 0.2s; margin-bottom: 14px;
    }
    .dropzone:hover, .dropzone.has-file { border-color: var(--accent); background: rgba(59, 130, 246, 0.06); }
    .dropzone.has-file { border-style: solid; border-color: var(--green); background: rgba(16, 185, 129, 0.06); }
    .dropzone input[type="file"] { position: absolute; inset: 0; opacity: 0; cursor: pointer; width: 100%; height: 100%; }
    .dz-title { font-size: 0.94rem; font-weight: 600; color: var(--text); }
    .dz-sub { font-size: 0.78rem; color: var(--muted); word-break: break-word; }
    .dropzone-compact { padding: 16px 14px; flex-direction: row; text-align: left; justify-content: flex-start; gap: 12px; }

    .field { display: flex; flex-direction: column; gap: 6px; margin-bottom: 12px; }
    label { font-size: 0.8rem; font-weight: 600; color: var(--muted); }
    input[type="text"], select {
      width: 100%; background: var(--surface); border: 1px solid var(--border-strong);
      border-radius: 11px; color: var(--text); padding: 12px 13px; font-size: 0.94rem; outline: none;
    }
    input[type="text"]:focus, select:focus { border-color: var(--accent); }

    .qty-row {
      display: flex; align-items: center; justify-content: space-between;
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 12px; padding: 10px 12px; margin-bottom: 12px;
    }
    .qty-controls { display: flex; align-items: center; gap: 12px; }
    .qty-btn {
      width: 36px; height: 36px; border-radius: 10px;
      background: var(--card); border: 1px solid var(--border-strong);
      color: var(--text); font-size: 1.2rem; font-weight: 700; cursor: pointer; display: grid; place-items: center;
    }
    .qty-val { font-size: 1.05rem; font-weight: 700; min-width: 24px; text-align: center; font-variant-numeric: tabular-nums; }

    .switch-row {
      display: flex; align-items: center; justify-content: space-between;
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 12px; padding: 12px 14px; margin-bottom: 14px; cursor: pointer;
    }
    .switch-row span { font-size: 0.9rem; font-weight: 600; color: var(--text); }
    .switch-row small { display: block; font-size: 0.75rem; color: var(--muted); font-weight: 400; }
    .switch {
      appearance: none; width: 46px; height: 26px; border-radius: 999px;
      background: #2b3345; position: relative; cursor: pointer; flex-shrink: 0; transition: background 0.2s;
    }
    .switch::after {
      content: ""; position: absolute; top: 3px; left: 3px;
      width: 20px; height: 20px; border-radius: 50%; background: #fff; transition: transform 0.2s;
    }
    .switch:checked { background: var(--accent); }
    .switch:checked::after { transform: translateX(20px); }

    .btn {
      display: inline-flex; align-items: center; justify-content: center; gap: 8px;
      width: 100%; border: none; border-radius: 12px; padding: 14px 16px;
      font-size: 0.96rem; font-weight: 700; cursor: pointer; text-decoration: none;
      transition: transform 0.08s, opacity 0.15s;
    }
    .btn:active { transform: scale(0.985); }
    .btn:disabled { opacity: 0.45; cursor: not-allowed; transform: none; }
    .btn-primary { background: var(--green); color: #fff; box-shadow: 0 8px 20px rgba(16, 185, 129, 0.22); }
    .btn-primary:hover:not(:disabled) { background: var(--green-hover); }
    .btn-accent { background: var(--accent); color: #fff; }
    .btn-ghost { background: var(--surface); color: var(--text); border: 1px solid var(--border-strong); font-weight: 600; padding: 12px; }

    .summary-box {
      background: linear-gradient(135deg, rgba(16, 185, 129, 0.1), rgba(59, 130, 246, 0.08));
      border: 1px solid rgba(16, 185, 129, 0.28); border-radius: 14px;
      padding: 14px 16px; display: flex; justify-content: space-between; align-items: center; margin: 14px 0;
    }
    .summary-price { font-size: 1.55rem; font-weight: 800; color: #34d399; font-variant-numeric: tabular-nums; letter-spacing: -0.02em; }

    .tip {
      background: var(--surface); border-left: 3px solid var(--accent);
      border-radius: 10px; padding: 11px 12px; font-size: 0.82rem; color: #c7d2e8; margin-bottom: 14px;
    }

    .qr-card { background: #fff; padding: 14px; border-radius: 16px; display: inline-block; box-shadow: 0 10px 25px rgba(0, 0, 0, 0.4); }
    .pix-code {
      background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px;
      font-family: ui-monospace, Consolas, monospace; font-size: 0.74rem; color: #cbd5e1;
      word-break: break-all; max-height: 76px; overflow-y: auto; margin: 12px 0;
    }

    .status-hero { text-align: center; padding: 10px 4px; }
    .spinner {
      width: 48px; height: 48px; margin: 0 auto 14px;
      border: 4px solid rgba(59, 130, 246, 0.2); border-top-color: var(--accent);
      border-radius: 50%; animation: spin 0.9s linear infinite;
    }
    @keyframes spin { to { transform: rotate(360deg); } }

    .pulse-row { display: flex; align-items: center; justify-content: center; gap: 8px; font-size: 0.83rem; color: #60a5fa; margin-top: 12px; }
    .pulse-dot { width: 8px; height: 8px; border-radius: 50%; background: #60a5fa; animation: pulse 1.3s ease-in-out infinite; }
    @keyframes pulse { 0%, 100% { opacity: 0.35; transform: scale(0.9); } 50% { opacity: 1; transform: scale(1.25); } }

    .msg-err { color: #f87171; font-size: 0.84rem; margin-top: 10px; text-align: center; font-weight: 500; }
    .footer-note { text-align: center; font-size: 0.75rem; color: var(--muted); padding: 4px 8px; }
    .hidden { display: none !important; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="brand">
      <div class="brand-left">
        <div class="logo">
          <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="6 9 6 2 18 2 18 9"/><path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="8"/>
          </svg>
        </div>
        <div>
          <h1 id="machineName">Impressão Expressa</h1>
          <div class="sub" id="priceHint">Carregando tarifas...</div>
        </div>
      </div>
      <span id="statusBadge" class="pill warn"><span class="dot"></span>Checando</span>
    </div>

    <div class="stepper" id="stepper">
      <div class="st-item active" id="st1">1. Arquivo</div>
      <div class="st-item" id="st2">2. Ajustes</div>
      <div class="st-item" id="st3">3. Pix</div>
      <div class="st-item" id="st4">4. Pronto</div>
    </div>

    <div id="blockedCard" class="card hidden" style="text-align:center;">
      <div style="color:#f87171; margin-bottom:8px;">
        <svg width="42" height="42" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
      </div>
      <h2 style="margin:0 0 6px; font-size:1.05rem;">Totem indisponível agora</h2>
      <p id="blockedReason" style="margin:0 0 16px; color:var(--muted); font-size:0.88rem;"></p>
      <button class="btn btn-ghost" onclick="loadPublicStatus()">Tentar novamente</button>
    </div>

    <div id="stepUpload" class="card hidden">
      <div class="service-grid">
        <button id="tabDoc" class="srv-btn active" onclick="setTab('doc')">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
          PDF / Foto
        </button>
        <button id="tabId" class="srv-btn" onclick="setTab('id')">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="5" width="20" height="14" rx="2"/><line x1="2" y1="10" x2="22" y2="10"/></svg>
          RG / CNH
        </button>
        <button id="tabScan" class="srv-btn" onclick="setTab('scan')">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="18" height="18" rx="2"/><line x1="3" y1="12" x2="21" y2="12"/></svg>
          Xerox / Scan
        </button>
      </div>

      <div id="panelDoc">
        <div class="dropzone" id="dzDoc">
          <input id="fileDoc" type="file" accept=".pdf,image/*,.heic,.heif" onchange="onFilePick('fileDoc','dzDoc','dzDocTitle','dzDocSub')" />
          <svg width="30" height="30" viewBox="0 0 24 24" fill="none" stroke="#60a5fa" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>
          <div class="dz-title" id="dzDocTitle">Toque para escolher o arquivo</div>
          <div class="dz-sub" id="dzDocSub">PDF, foto da galeria, boleto ou comprovante</div>
        </div>
        <button id="btnUploadDoc" class="btn btn-primary" onclick="uploadDoc()">Continuar</button>
      </div>

      <div id="panelId" class="hidden">
        <div class="dropzone dropzone-compact" id="dzFront">
          <input id="fileFront" type="file" accept="image/*,.heic,.heif" onchange="onFilePick('fileFront','dzFront','dzFrontTitle','dzFrontSub')" />
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#60a5fa" stroke-width="2" style="flex-shrink:0;"><rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="11" r="2"/><path d="M14 10h4M14 14h4"/></svg>
          <div>
            <div class="dz-title" id="dzFrontTitle">Foto da FRENTE</div>
            <div class="dz-sub" id="dzFrontSub">Toque para tirar foto ou abrir galeria</div>
          </div>
        </div>
        <div class="dropzone dropzone-compact" id="dzBack">
          <input id="fileBack" type="file" accept="image/*,.heic,.heif" onchange="onFilePick('fileBack','dzBack','dzBackTitle','dzBackSub')" />
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#60a5fa" stroke-width="2" style="flex-shrink:0;"><rect x="3" y="5" width="18" height="14" rx="2"/><line x1="7" y1="10" x2="17" y2="10"/><line x1="7" y1="14" x2="13" y2="14"/></svg>
          <div>
            <div class="dz-title" id="dzBackTitle">Foto do VERSO</div>
            <div class="dz-sub" id="dzBackSub">Montamos os dois lados em 1 folha A4</div>
          </div>
        </div>
        <button id="btnUploadId" class="btn btn-primary" onclick="uploadId()">Montar Frente e Verso</button>
      </div>

      <div id="panelScan" class="hidden">
        <div class="field">
          <label for="scanMode">Serviço desejado</label>
          <select id="scanMode" onchange="updateScanUI()">
            <option value="XEROX">Tirar Xerox (Imprimir no papel A4)</option>
            <option value="SCAN_PDF">Digitalizar (Baixar PDF no celular)</option>
          </select>
        </div>
        <div class="field">
          <label for="scanSource">Onde está a folha?</label>
          <select id="scanSource" onchange="updateScanUI()">
            <option value="Platen">No Vidro (1 folha por vez)</option>
            <option value="Feeder">Alimentador Superior / ADF (várias folhas)</option>
          </select>
        </div>
        <div class="field hidden" id="scanColorWrap">
          <label for="scanColor">Cor do PDF</label>
          <select id="scanColor">
            <option value="RGB24">Colorido</option>
            <option value="Grayscale8">Preto e Branco</option>
          </select>
        </div>
        <label class="switch-row hidden" id="scanDuplexWrap">
          <div>
            <span>Ler frente e verso</span>
            <small>Digitaliza os dois lados das folhas no ADF</small>
          </div>
          <input id="scanAdfDuplex" type="checkbox" class="switch" />
        </label>
        <div class="tip" id="scanTip"></div>
        <button id="btnStartScan" class="btn btn-primary" onclick="runScan(false)">Escanear Agora</button>
      </div>

      <div id="uploadErr" class="msg-err"></div>
    </div>

    <div id="stepScanMore" class="card hidden">
      <div style="display:flex; align-items:center; gap:10px; margin-bottom:10px;">
        <span class="pill ok"><span class="dot"></span>Capturado</span>
        <strong id="scanMoreInfo" style="font-size:0.95rem;">1 página lida</strong>
      </div>
      <div class="tip">
        Quer adicionar o verso ou outra página? Troque o papel no vidro e toque em <strong>+ Escanear outra página</strong>.
      </div>
      <div style="display:grid; gap:10px;">
        <button id="btnScanAdd" class="btn btn-accent" onclick="runScan(true)">+ Escanear outra página</button>
        <button class="btn btn-primary" onclick="finishScanToConfig()">Finalizar e ver valor</button>
        <button class="btn btn-ghost" onclick="resetFlow()">Cancelar</button>
      </div>
      <div id="scanMoreErr" class="msg-err"></div>
    </div>

    <div id="stepConfig" class="card hidden">
      <div style="display:flex; align-items:center; gap:10px; margin-bottom:14px;">
        <div style="width:36px; height:36px; border-radius:10px; background:var(--accent-soft); display:grid; place-items:center; color:#60a5fa; flex-shrink:0;">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
        </div>
        <div style="min-width:0;">
          <div id="cfgFilename" style="font-weight:700; font-size:0.93rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">Arquivo</div>
          <div id="cfgOrigInfo" style="font-size:0.78rem; color:var(--muted);">1 página</div>
        </div>
      </div>

      <div id="cfgPrintOptions">
        <div class="field" id="rangeWrap">
          <label for="cfgRange">Quais páginas imprimir? (deixe vazio para todas)</label>
          <input id="cfgRange" type="text" placeholder="Ex.: 1-3 ou 1, 4" oninput="debouncedRecalc()" />
        </div>

        <div class="qty-row">
          <div>
            <div style="font-size:0.9rem; font-weight:600;">Número de cópias</div>
            <div style="font-size:0.75rem; color:var(--muted);">Ajuste com + ou −</div>
          </div>
          <div class="qty-controls">
            <button type="button" class="qty-btn" onclick="stepCopies(-1)">−</button>
            <span class="qty-val" id="cfgCopiesDisp">1</span>
            <button type="button" class="qty-btn" onclick="stepCopies(1)">+</button>
            <input id="cfgCopies" type="hidden" value="1" />
          </div>
        </div>

        <label class="switch-row" id="duplexWrap">
          <div>
            <span>Frente e verso (Duplex)</span>
            <small>Economiza papel imprimindo dos dois lados</small>
          </div>
          <input id="cfgDuplex" type="checkbox" class="switch" onchange="recalcQuote()" />
        </label>
      </div>

      <div class="summary-box">
        <div>
          <div id="cfgTotalLabel" style="font-size:0.76rem; color:var(--muted); text-transform:uppercase; letter-spacing:0.04em;">Total</div>
          <div id="cfgPagesInfo" style="font-weight:600; font-size:0.92rem; margin-top:2px;">1 página</div>
        </div>
        <div class="summary-price" id="cfgAmount">R$ 0,00</div>
      </div>

      <div style="display:grid; gap:9px;">
        <button id="btnPix" class="btn btn-primary" onclick="gerarPix()">Pagar com Pix</button>
        <button class="btn btn-ghost" onclick="resetFlow()">Trocar arquivo</button>
      </div>
      <div id="cfgErr" class="msg-err"></div>
    </div>

    <div id="stepPix" class="card hidden" style="text-align:center;">
      <div style="font-size:0.8rem; color:var(--muted); text-transform:uppercase; letter-spacing:0.05em;">Pague via Pix</div>
      <div class="summary-price" id="pixAmount" style="margin:4px 0 12px;">R$ 0,00</div>

      <div style="font-size:0.84rem; color:var(--muted); margin:0 0 14px; line-height:1.45;">
        1. Toque em <strong>Copiar código Pix</strong><br/>
        2. Abra o app do seu banco em <strong>Pix Copia e Cola</strong><br/>
        3. Cole e confirme — a impressão sai na hora
      </div>

      <div style="display:grid; gap:9px; margin-bottom:10px;">
        <button id="btnCopyPix" class="btn btn-primary" onclick="copyPix()">Copiar código Pix (Copia e Cola)</button>
        <button id="btnMockPay" class="btn btn-accent hidden" onclick="simularPagamento()">
          Simular Pagamento (Modo Teste)
        </button>
      </div>

      <div class="pix-code" id="pixCode" style="margin-bottom:10px;"></div>

      <details style="margin:6px 0 12px;">
        <summary style="cursor:pointer; font-size:0.82rem; color:var(--muted); padding:6px;">
          Outra pessoa vai pagar? Mostrar QR Code
        </summary>
        <div style="margin-top:10px;">
          <div class="qr-card" id="pixQrSvg"></div>
        </div>
      </details>

      <div style="display:grid; gap:9px;">
        <button class="btn btn-ghost" onclick="resetFlow()">Cancelar pedido</button>
      </div>

      <div class="pulse-row" id="pixWaitHint">
        <span class="pulse-dot"></span>
        <span id="pixWaitText">Aguardando confirmação automática...</span>
      </div>
      <div id="pixErr" class="msg-err"></div>
    </div>

    <div id="stepStatus" class="card hidden">
      <div class="status-hero">
        <div id="stVisual"><div class="spinner"></div></div>
        <h2 id="stTitle" style="margin:0 0 6px; font-size:1.15rem;">Imprimindo...</h2>
        <p id="stMsg" style="margin:0; color:var(--muted); font-size:0.9rem;"></p>
      </div>

      <div style="display:grid; gap:10px; margin-top:16px;">
        <a id="btnDownloadPdf" class="btn btn-primary hidden" href="#" download>Baixar PDF no Celular</a>
        <div id="stPrivacy" class="pill ok hidden" style="justify-content:center; padding:8px 12px;">
          <span class="dot"></span>Arquivo apagado por privacidade (LGPD)
        </div>
        <button id="btnNewPrint" class="btn btn-ghost hidden" onclick="resetFlow()">Fazer outro pedido</button>
      </div>
    </div>

    <div class="footer-note">
      Seus arquivos são apagados automaticamente após o uso.<br/>
      Falha física na máquina estorna o Pix na hora.
    </div>
  </div>

  <script>
    let currentJob = null;
    let pollTimer = null;
    let recalcTimer = null;

    function brl(v) { return "R$ " + Number(v || 0).toFixed(2).replace(".", ","); }

    function setStep(num) {
      for (let i = 1; i <= 4; i++) {
        const el = document.getElementById("st" + i);
        el.classList.remove("active", "done");
        if (i < num) el.classList.add("done");
        else if (i === num) el.classList.add("active");
      }
    }

    function showOnly(id) {
      for (const el of ["blockedCard", "stepUpload", "stepScanMore", "stepConfig", "stepPix", "stepStatus"]) {
        document.getElementById(el).classList.toggle("hidden", el !== id);
      }
      if (id === "stepUpload" || id === "stepScanMore") setStep(1);
      else if (id === "stepConfig") setStep(2);
      else if (id === "stepPix") setStep(3);
      else if (id === "stepStatus") setStep(4);
    }

    function onFilePick(inputId, dzId, titleId, subId) {
      const f = document.getElementById(inputId).files[0];
      const dz = document.getElementById(dzId);
      if (f) {
        dz.classList.add("has-file");
        document.getElementById(titleId).textContent = f.name;
        const kb = Math.max(1, Math.round(f.size / 1024));
        document.getElementById(subId).textContent =
          kb > 1024 ? `${(kb / 1024).toFixed(1)} MB • Pronto para enviar` : `${kb} KB • Pronto para enviar`;
      } else {
        dz.classList.remove("has-file");
      }
    }

    function setTab(t) {
      document.getElementById("tabDoc").classList.toggle("active", t === "doc");
      document.getElementById("tabId").classList.toggle("active", t === "id");
      document.getElementById("tabScan").classList.toggle("active", t === "scan");
      document.getElementById("panelDoc").classList.toggle("hidden", t !== "doc");
      document.getElementById("panelId").classList.toggle("hidden", t !== "id");
      document.getElementById("panelScan").classList.toggle("hidden", t !== "scan");
      document.getElementById("uploadErr").textContent = "";
      if (t === "scan") updateScanUI();
    }

    function updateScanUI() {
      const mode = document.getElementById("scanMode").value;
      const source = document.getElementById("scanSource").value;
      document.getElementById("scanColorWrap").classList.toggle("hidden", mode !== "SCAN_PDF");
      document.getElementById("scanDuplexWrap").classList.toggle("hidden", source !== "Feeder");
      document.getElementById("scanTip").textContent = (source === "Feeder")
        ? "Coloque as folhas viradas para cima no alimentador superior (ADF) e toque em Escanear Agora."
        : "Levante a tampa, coloque a folha virada para baixo no vidro, feche e toque em Escanear Agora.";
    }

    async function loadPublicStatus() {
      try {
        const res = await fetch("/api/public/status");
        const d = await res.json();
        document.getElementById("machineName").textContent = d.machine_name;
        const p1 = brl(d.price_first_page);
        const p2 = brl(d.price_extra_page);
        const ps = brl(d.price_scan_page);
        document.getElementById("priceHint").textContent = `Imprimir ${p1} (+${p2}) • Scan ${ps}`;

        const b = document.getElementById("statusBadge");
        if (d.available) {
          b.className = "pill ok";
          b.innerHTML = '<span class="dot"></span>Pronta';
          if (!currentJob) showOnly("stepUpload");
        } else {
          b.className = "pill err";
          b.innerHTML = '<span class="dot"></span>Indisponível';
          if (!currentJob) {
            document.getElementById("blockedReason").textContent = d.reason;
            showOnly("blockedCard");
          }
        }
      } catch (e) {
        const b = document.getElementById("statusBadge");
        b.className = "pill err";
        b.innerHTML = '<span class="dot"></span>Offline';
      }
    }

    async function uploadDoc() {
      const f = document.getElementById("fileDoc").files[0];
      const err = document.getElementById("uploadErr");
      err.textContent = "";
      if (!f) { err.textContent = "Toque na área pontilhada para escolher um arquivo."; return; }

      const btn = document.getElementById("btnUploadDoc");
      btn.disabled = true; btn.textContent = "Lendo arquivo...";
      try {
        const fd = new FormData();
        fd.append("file", f);
        const res = await fetch("/api/jobs/upload", { method: "POST", body: fd });
        const d = await res.json();
        if (!res.ok) throw new Error(d.detail || "Erro ao enviar arquivo");
        openConfig(d);
      } catch (e) {
        err.textContent = e.message;
      } finally {
        btn.disabled = false; btn.textContent = "Continuar";
      }
    }

    async function uploadId() {
      const f1 = document.getElementById("fileFront").files[0];
      const f2 = document.getElementById("fileBack").files[0];
      const err = document.getElementById("uploadErr");
      err.textContent = "";
      if (!f1 || !f2) { err.textContent = "Selecione a foto da frente e do verso."; return; }

      const btn = document.getElementById("btnUploadId");
      btn.disabled = true; btn.textContent = "Montando folha A4...";
      try {
        const fd = new FormData();
        fd.append("front", f1);
        fd.append("back", f2);
        const res = await fetch("/api/jobs/upload-id", { method: "POST", body: fd });
        const d = await res.json();
        if (!res.ok) throw new Error(d.detail || "Erro ao montar documento");
        openConfig(d);
      } catch (e) {
        err.textContent = e.message;
      } finally {
        btn.disabled = false; btn.textContent = "Montar Frente e Verso";
      }
    }

    async function runScan(append) {
      const mode = document.getElementById("scanMode").value;
      const source = append ? "Platen" : document.getElementById("scanSource").value;
      const color = (mode === "SCAN_PDF") ? document.getElementById("scanColor").value : "Grayscale8";
      const adf_duplex = (source === "Feeder") && document.getElementById("scanAdfDuplex").checked;

      const btn = document.getElementById(append ? "btnScanAdd" : "btnStartScan");
      const err = document.getElementById(append ? "scanMoreErr" : "uploadErr");
      const oldTxt = btn.textContent;
      err.textContent = "";
      btn.disabled = true;
      btn.textContent = "Escaneando na máquina...";

      try {
        const res = await fetch("/api/jobs/scan", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            mode, source, color, adf_duplex,
            job_id: append && currentJob ? currentJob.id : null,
          }),
        });
        const d = await res.json();
        if (!res.ok) throw new Error(d.detail || "Falha ao escanear");
        currentJob = d;

        if (source === "Platen") {
          const p = d.orig_pages;
          document.getElementById("scanMoreInfo").textContent =
            `${p} ${p === 1 ? "página" : "páginas"} (${brl(d.amount)})`;
          showOnly("stepScanMore");
        } else {
          openConfig(d);
        }
      } catch (e) {
        err.textContent = e.message;
      } finally {
        btn.disabled = false;
        btn.textContent = oldTxt;
      }
    }

    function finishScanToConfig() { if (currentJob) openConfig(currentJob); }

    function openConfig(job) {
      currentJob = job;
      const isScanOnly = job.job_type === "SCAN_PDF";
      document.getElementById("cfgFilename").textContent = job.filename;
      document.getElementById("cfgOrigInfo").textContent =
        `${job.orig_pages} ${job.orig_pages === 1 ? "página detectada" : "páginas detectadas"}`;
      document.getElementById("cfgRange").value = "";
      document.getElementById("cfgCopies").value = job.copies || 1;
      document.getElementById("cfgCopiesDisp").textContent = job.copies || 1;
      document.getElementById("cfgDuplex").checked = Boolean(job.duplex);

      document.getElementById("cfgPrintOptions").classList.toggle("hidden", isScanOnly);
      document.getElementById("rangeWrap").classList.toggle("hidden", isScanOnly || job.orig_pages <= 1);
      document.getElementById("duplexWrap").classList.toggle("hidden", isScanOnly || job.orig_pages <= 1);
      document.getElementById("cfgTotalLabel").textContent = isScanOnly ? "PDF Digital" : "Total a imprimir";
      document.getElementById("btnPix").textContent = isScanOnly ? "Pagar Pix e Baixar PDF" : "Pagar Pix e Imprimir";

      updateQuoteUI(job);
      showOnly("stepConfig");
    }

    function stepCopies(delta) {
      const inp = document.getElementById("cfgCopies");
      const next = Math.max(1, Math.min(50, (parseInt(inp.value, 10) || 1) + delta));
      inp.value = next;
      document.getElementById("cfgCopiesDisp").textContent = next;
      recalcQuote();
    }

    function debouncedRecalc() {
      clearTimeout(recalcTimer);
      recalcTimer = setTimeout(recalcQuote, 350);
    }

    function updateQuoteUI(job) {
      currentJob = job;
      const tot = job.total_billable_pages;
      if (job.job_type === "SCAN_PDF") {
        document.getElementById("cfgPagesInfo").textContent = `${tot} ${tot === 1 ? "página" : "páginas"}`;
      } else {
        document.getElementById("cfgPagesInfo").textContent =
          `${tot} ${tot === 1 ? "página" : "páginas"} (${job.selected_pages} × ${job.copies})`;
      }
      document.getElementById("cfgAmount").textContent = brl(job.amount);
    }

    async function recalcQuote() {
      if (!currentJob || currentJob.job_type === "SCAN_PDF") return;
      const err = document.getElementById("cfgErr");
      err.textContent = "";
      const body = {
        page_range: document.getElementById("cfgRange").value.trim(),
        copies: parseInt(document.getElementById("cfgCopies").value, 10) || 1,
        duplex: document.getElementById("cfgDuplex").checked,
      };
      const res = await fetch(`/api/jobs/${currentJob.id}/configure`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const d = await res.json();
      if (!res.ok) {
        err.textContent = d.detail || "Configuração inválida";
        document.getElementById("btnPix").disabled = true;
      } else {
        document.getElementById("btnPix").disabled = false;
        updateQuoteUI(d);
      }
    }

    async function gerarPix() {
      if (!currentJob) return;
      const btn = document.getElementById("btnPix");
      const err = document.getElementById("cfgErr");
      const oldTxt = btn.textContent;
      err.textContent = "";
      btn.disabled = true; btn.textContent = "Gerando Pix...";
      try {
        const res = await fetch(`/api/jobs/${currentJob.id}/pix`, { method: "POST" });
        const d = await res.json();
        if (!res.ok) throw new Error(d.detail || "Não foi possível gerar o Pix");
        currentJob = d;
        document.getElementById("pixAmount").textContent = brl(d.amount);
        document.getElementById("pixCode").textContent = d.pix_code;
        document.getElementById("pixQrSvg").innerHTML = d.pix_qr_svg || "";

        const isMock = d.pix_mode === "MOCK";
        document.getElementById("btnMockPay").classList.toggle("hidden", !isMock);
        document.getElementById("pixWaitText").textContent = isMock
          ? "Modo Teste ativo — use o botão azul acima."
          : "Assim que o banco confirmar, libera na hora!";

        showOnly("stepPix");
        if (!isMock) startPolling();
      } catch (e) {
        err.textContent = e.message;
      } finally {
        btn.disabled = false; btn.textContent = oldTxt;
      }
    }

    async function copyPix() {
      const txt = document.getElementById("pixCode").textContent;
      const btn = document.getElementById("btnCopyPix");
      try {
        await navigator.clipboard.writeText(txt);
        btn.textContent = "Código Pix copiado!";
        setTimeout(() => btn.textContent = "Copiar código Pix", 2400);
      } catch (_) {
        alert("Selecione e copie o código Pix exibido na tela.");
      }
    }

    async function simularPagamento() {
      const btn = document.getElementById("btnMockPay");
      const err = document.getElementById("pixErr");
      err.textContent = "";
      btn.disabled = true; btn.textContent = "Confirmando...";
      try {
        const res = await fetch(`/api/jobs/${currentJob.id}/pay-mock`, { method: "POST" });
        const d = await res.json();
        if (!res.ok) throw new Error(d.detail || "Erro ao confirmar pagamento");
        showOnly("stepStatus");
        startPolling();
      } catch (e) {
        err.textContent = e.message;
        btn.disabled = false; btn.textContent = "Simular Pagamento (Modo Teste)";
      }
    }

    const ICON_OK = `<svg width="54" height="54" viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2.2" style="margin-bottom:10px;"><circle cx="12" cy="12" r="10"/><polyline points="8 12.5 11 15.5 16.5 9.5"/></svg>`;
    const ICON_WARN = `<svg width="54" height="54" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2.2" style="margin-bottom:10px;"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`;

    function startPolling() {
      if (pollTimer) clearInterval(pollTimer);
      const check = async () => {
        if (!currentJob) return;
        try {
          const res = await fetch(`/api/jobs/${currentJob.id}`);
          const d = await res.json();
          if (d.status === "AWAITING_PAYMENT") return;

          showOnly("stepStatus");
          const vis = document.getElementById("stVisual");
          const title = document.getElementById("stTitle");
          const msg = document.getElementById("stMsg");
          const priv = document.getElementById("stPrivacy");
          const btnNew = document.getElementById("btnNewPrint");
          const btnDl = document.getElementById("btnDownloadPdf");

          if (d.status === "PAID" || d.status === "PRINTING") {
            vis.innerHTML = '<div class="spinner"></div>';
            title.textContent = d.job_type === "SCAN_PDF" ? "Gerando seu PDF..." : "Imprimindo agora...";
            msg.textContent = d.job_type === "SCAN_PDF"
              ? "Pagamento confirmado! Preparando o arquivo."
              : "Pagamento aprovado! Retire suas folhas na bandeja assim que sair.";
          } else if (d.status === "COMPLETED") {
            clearInterval(pollTimer);
            vis.innerHTML = ICON_OK;
            if (d.job_type === "SCAN_PDF") {
              title.textContent = "PDF pronto!";
              msg.textContent = "Toque abaixo para baixar. O arquivo se apaga sozinho em 15 minutos.";
              btnDl.href = `/api/jobs/${d.id}/download`;
              btnDl.classList.remove("hidden");
            } else {
              title.textContent = "Impressão concluída!";
              msg.textContent = "Pode retirar suas folhas. Se usou o scanner, lembre-se do seu original!";
              btnDl.classList.add("hidden");
            }
            priv.classList.remove("hidden");
            btnNew.classList.remove("hidden");
          } else if (d.status === "REFUNDED") {
            clearInterval(pollTimer);
            vis.innerHTML = ICON_WARN;
            title.textContent = "Falha física — Pix devolvido";
            msg.textContent = "Detectamos um problema na impressora e estornamos seu pagamento automaticamente.";
            priv.classList.remove("hidden");
            btnNew.classList.remove("hidden");
          } else if (d.status === "REFUND_ERROR" || d.status === "FAILED") {
            clearInterval(pollTimer);
            vis.innerHTML = ICON_WARN;
            title.textContent = "Estorno enviado ao suporte";
            msg.textContent = `O pedido #${d.id} falhou na impressão e já foi sinalizado para devolução.`;
            priv.classList.remove("hidden");
            btnNew.classList.remove("hidden");
          }
        } catch (_) {}
      };
      check();
      pollTimer = setInterval(check, 2000);
    }

    function resetFlow() {
      if (pollTimer) clearInterval(pollTimer);
      currentJob = null;
      for (const id of ["fileDoc", "fileFront", "fileBack"]) document.getElementById(id).value = "";
      for (const id of ["dzDoc", "dzFront", "dzBack"]) document.getElementById(id).classList.remove("has-file");
      document.getElementById("dzDocTitle").textContent = "Toque para escolher o arquivo";
      document.getElementById("dzDocSub").textContent = "PDF, foto da galeria, boleto ou comprovante";
      document.getElementById("dzFrontTitle").textContent = "Foto da FRENTE";
      document.getElementById("dzFrontSub").textContent = "Toque para tirar foto ou abrir galeria";
      document.getElementById("dzBackTitle").textContent = "Foto do VERSO";
      document.getElementById("dzBackSub").textContent = "Montamos os dois lados em 1 folha A4";
      document.getElementById("btnDownloadPdf").classList.add("hidden");
      document.getElementById("stPrivacy").classList.add("hidden");
      document.getElementById("btnNewPrint").classList.add("hidden");
      loadPublicStatus();
    }

    loadPublicStatus();
  </script>
</body>
</html>
"""

ADMIN_HTML = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="theme-color" content="#090b10" />
  <link rel="manifest" href="/manifest.json" />
  <title>Totem Admin — Técnico</title>
  <style>
    :root {
      --bg: #090b10;
      --card: #12161f;
      --surface: #181e2a;
      --border: rgba(255, 255, 255, 0.08);
      --border-strong: rgba(255, 255, 255, 0.16);
      --text: #f3f6fc;
      --muted: #8f9bb3;
      --accent: #3b82f6;
      --green: #10b981;
      --amber: #f59e0b;
      --red: #ef4444;
    }

    * { box-sizing: border-box; }
    body {
      margin: 0; min-height: 100vh; padding: 18px 16px 44px;
      font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at top right, #141c2f 0%, var(--bg) 55%);
      color: var(--text);
    }

    .wrap { max-width: 1040px; margin: 0 auto; display: grid; gap: 16px; }

    .topbar {
      display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px;
      background: var(--card); border: 1px solid var(--border); border-radius: 16px; padding: 14px 18px;
    }
    .topbar h1 { margin: 0; font-size: 1.15rem; font-weight: 700; }
    .topbar .sub { font-size: 0.78rem; color: var(--muted); margin-top: 2px; }

    .alert-banner {
      background: rgba(239, 68, 68, 0.14); border: 1px solid rgba(239, 68, 68, 0.4);
      color: #fca5a5; border-radius: 12px; padding: 11px 15px;
      font-size: 0.86rem; font-weight: 600; display: flex; align-items: center; gap: 10px;
    }

    .bar-controls {
      display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;
    }
    .nav {
      display: inline-flex; gap: 5px;
      background: var(--card); border: 1px solid var(--border); padding: 5px; border-radius: 12px;
    }
    .nav-btn {
      background: transparent; color: var(--muted); border: none; border-radius: 8px;
      padding: 8px 14px; font-size: 0.84rem; font-weight: 600; cursor: pointer; transition: all 0.15s;
    }
    .nav-btn.active { background: var(--accent); color: #fff; }
    .nav-btn.period-active { background: var(--surface); color: #fff; border: 1px solid var(--border-strong); }

    .card {
      background: var(--card); border: 1px solid var(--border);
      border-radius: 16px; padding: 18px; box-shadow: 0 10px 28px rgba(0, 0, 0, 0.28);
    }
    h2 {
      margin: 0 0 14px; font-size: 0.88rem; font-weight: 700; color: var(--muted);
      text-transform: uppercase; letter-spacing: 0.04em;
    }

    .grid-kpi { display: grid; grid-template-columns: repeat(auto-fit, minmax(155px, 1fr)); gap: 12px; }
    .grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(310px, 1fr)); gap: 16px; }

    .kpi { background: var(--surface); border: 1px solid var(--border); border-radius: 13px; padding: 14px; }
    .kpi .k { font-size: 0.75rem; color: var(--muted); font-weight: 600; }
    .kpi .v { font-size: 1.32rem; font-weight: 800; margin-top: 5px; font-variant-numeric: tabular-nums; }

    .pill {
      display: inline-flex; align-items: center; gap: 6px;
      padding: 5px 11px; border-radius: 999px; font-size: 0.74rem; font-weight: 700;
    }
    .pill .dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
    .pill.ok { background: rgba(16, 185, 129, 0.15); color: #34d399; }
    .pill.err { background: rgba(239, 68, 68, 0.15); color: #f87171; }
    .pill.warn { background: rgba(245, 158, 11, 0.15); color: #fbbf24; }

    .row { display: flex; gap: 12px; flex-wrap: wrap; align-items: end; }
    .field { display: flex; flex-direction: column; gap: 6px; flex: 1; min-width: 155px; }
    label { font-size: 0.78rem; font-weight: 600; color: var(--muted); }
    input, select {
      background: var(--surface); border: 1px solid var(--border-strong);
      border-radius: 10px; color: var(--text); padding: 10px 12px; font-size: 0.9rem; outline: none;
    }
    input:focus, select:focus { border-color: var(--accent); }

    .btn {
      background: var(--green); color: #fff; border: none; border-radius: 10px;
      padding: 10px 15px; font-size: 0.85rem; font-weight: 700; cursor: pointer;
      display: inline-flex; align-items: center; justify-content: center; gap: 6px; text-decoration: none;
    }
    .btn:disabled { opacity: 0.45; cursor: not-allowed; }
    .btn.secondary { background: var(--surface); color: var(--text); border: 1px solid var(--border-strong); font-weight: 600; }
    .btn.accent-btn { background: var(--accent); }
    .btn.warn-btn { background: #d97706; }
    .btn.danger-btn { background: #dc2626; }
    .btn.mini { padding: 5px 9px; font-size: 0.74rem; border-radius: 7px; }

    .supply { margin-top: 12px; }
    .supply-head { display: flex; justify-content: space-between; font-size: 0.82rem; margin-bottom: 5px; }
    .bar-bg { height: 8px; background: #0c1018; border-radius: 999px; overflow: hidden; }
    .bar-fill { height: 100%; background: linear-gradient(90deg, #3b82f6, #10b981); border-radius: 999px; transition: width 0.3s; }
    .bar-fill.low { background: var(--red); }

    .qr-box { background: #fff; padding: 12px; border-radius: 14px; display: inline-block; }
    .gw-box { background: var(--surface); border: 1px solid var(--border-strong); border-radius: 12px; padding: 14px; margin-top: 12px; }

    table { width: 100%; border-collapse: collapse; font-size: 0.84rem; }
    th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.04em; }

    .toast {
      position: fixed; bottom: 20px; right: 20px; z-index: 99;
      background: #10b981; color: #fff; padding: 12px 18px; border-radius: 12px;
      font-size: 0.88rem; font-weight: 700; box-shadow: 0 10px 25px rgba(0, 0, 0, 0.45);
      opacity: 0; transform: translateY(12px); pointer-events: none; transition: all 0.25s;
    }
    .toast.show { opacity: 1; transform: translateY(0); }

    .hidden { display: none !important; }
    a.link { color: #60a5fa; text-decoration: none; font-size: 0.82rem; word-break: break-all; }
  </style>
</head>
<body>
  <div id="loginBox" class="wrap" style="max-width: 360px; margin-top: 72px;">
    <div class="card">
      <h1 style="margin:0 0 4px; font-size:1.3rem;">Painel Técnico</h1>
      <p style="margin:0 0 18px; font-size:0.84rem; color:var(--muted);">Acesso administrativo completo (PIN inicial: 1234)</p>
      <div class="field">
        <label for="pinInput">PIN técnico</label>
        <input id="pinInput" type="password" inputmode="numeric" placeholder="••••" onkeydown="if(event.key==='Enter') doLogin()" />
      </div>
      <button class="btn" style="width:100%; margin-top:14px; padding:12px;" onclick="doLogin()">Acessar</button>
      <div style="text-align:center; margin-top:14px;">
        <a href="/parceiro" class="link">Sou dono da loja (ir para Portal Parceiro)</a>
      </div>
      <div id="loginErr" style="color:#f87171; font-size:0.83rem; margin-top:10px; text-align:center;"></div>
    </div>
  </div>

  <div id="appBox" class="wrap hidden">
    <div class="topbar">
      <div>
        <h1 id="hdrTitle">Totem Admin</h1>
        <div class="sub" id="hdrModel">Conectando à impressora...</div>
      </div>
      <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
        <span id="tunnelBadge" class="pill warn"><span class="dot"></span>Rede</span>
        <span id="hdrBadge" class="pill warn"><span class="dot"></span>...</span>
        <button class="btn secondary" onclick="refreshAll()">Atualizar</button>
        <button class="btn secondary" onclick="logout()">Sair</button>
      </div>
    </div>

    <div id="alertBanner" class="alert-banner hidden"></div>

    <div class="bar-controls">
      <div class="nav">
        <button id="navOverview" class="nav-btn active" onclick="setAdminTab('overview')">Visão Geral</button>
        <button id="navHistory" class="nav-btn" onclick="setAdminTab('history')">Histórico</button>
        <button id="navSettings" class="nav-btn" onclick="setAdminTab('settings')">Preços &amp; Config</button>
      </div>

      <div class="nav" id="periodBar">
        <button class="nav-btn" data-p="today" onclick="setPeriod('today')">Hoje</button>
        <button class="nav-btn period-active" data-p="month" onclick="setPeriod('month')">Este Mês</button>
        <button class="nav-btn" data-p="prev_month" onclick="setPeriod('prev_month')">Mês Passado</button>
        <button class="nav-btn" data-p="all" onclick="setPeriod('all')">Tudo</button>
      </div>
    </div>

    <!-- ABA 1: VISÃO GERAL -->
    <div id="tabOverview" style="display:grid; gap:16px;">
      <div class="card">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:14px;">
          <h2 style="margin:0;" id="periodTitle">Fechamento — Este Mês</h2>
          <div style="display:flex; gap:8px; flex-wrap:wrap;">
            <button class="btn secondary" onclick="copyWhatsAppReport()">Copiar Resumo WhatsApp</button>
            <button class="btn accent-btn" onclick="exportCSV()">Baixar CSV (Excel)</button>
          </div>
        </div>
        <div class="grid-kpi">
          <div class="kpi"><div class="k">Receita Bruta</div><div class="v" id="fGross" style="color:#34d399;">R$ 0,00</div></div>
          <div class="kpi"><div class="k">Repasse Loja</div><div class="v" id="fShare">R$ 0,00</div></div>
          <div class="kpi"><div class="k">Seu Líquido</div><div class="v" id="fNet" style="color:#60a5fa;">R$ 0,00</div></div>
          <div class="kpi"><div class="k">Páginas Pagas</div><div class="v" id="fPages">0</div></div>
          <div class="kpi"><div class="k">Manutenção</div><div class="v" id="fMaint" style="color:#fbbf24;">0</div></div>
          <div class="kpi"><div class="k">Desvios Fora</div><div class="v" id="fDev" style="color:#f87171;">0</div></div>
        </div>
      </div>

      <div class="grid2">
        <div class="card">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:14px;">
            <h2 style="margin:0;">Impressora ao Vivo (SNMP)</h2>
            <button id="btnTestPage" class="btn secondary mini" onclick="printTestPage()">Imprimir Página de Teste</button>
          </div>
          <div class="grid-kpi" style="grid-template-columns:1fr 1fr;">
            <div class="kpi"><div class="k">Motor</div><div class="v" id="mStatus" style="font-size:1.1rem;">-</div></div>
            <div class="kpi"><div class="k">Contador Físico</div><div class="v" id="mCounter" style="font-size:1.1rem;">-</div></div>
          </div>
          <div id="mFlags" style="margin-top:10px; font-size:0.83rem; color:#fbbf24;"></div>
          <div id="mAlerts" style="margin-top:6px; font-size:0.83rem; color:#f87171;"></div>
          <div id="suppliesBox"></div>
        </div>

        <div class="card" style="display:flex; flex-direction:column; justify-content:space-between; gap:14px;">
          <div>
            <h2>Modo Manutenção</h2>
            <p style="margin:0 0 12px; font-size:0.84rem; color:var(--muted);">
              Bloqueia o totem para clientes e registra todas as folhas impressas até encerrar sem gerar cobrança nem desvio.
            </p>
            <div id="maintOff">
              <div class="field" style="margin-bottom:10px;">
                <label for="maintReason">Classificar folhas como</label>
                <select id="maintReason">
                  <option value="MANUTENCAO">Manutenção Técnica / Teste</option>
                  <option value="USO_INTERNO">Uso Interno da Loja</option>
                </select>
              </div>
              <button class="btn warn-btn" style="width:100%;" onclick="toggleMaintenance(true)">Ativar Modo Manutenção</button>
            </div>
            <div id="maintOn" class="hidden">
              <div class="kpi" style="border-color:#d97706; margin-bottom:10px;">
                <div class="k">Em andamento</div>
                <div class="v" id="maintInfo" style="font-size:0.9rem; color:#fbbf24;"></div>
              </div>
              <button class="btn danger-btn" style="width:100%;" onclick="toggleMaintenance(false)">Encerrar e Fechar Contador</button>
            </div>
          </div>
        </div>
      </div>

      <div class="grid2">
        <div class="card">
          <h2>Acesso do Cliente (QR Code)</h2>
          <div class="row" style="align-items:center; gap:18px;">
            <div class="qr-box" id="qrSvg"></div>
            <div style="flex:1; min-width:190px; display:grid; gap:8px;">
              <a id="clientLink" class="link" href="#" target="_blank">-</a>
              <div id="tunnelHint" style="font-size:0.78rem; color:var(--muted);"></div>
              <div style="display:flex; gap:8px; flex-wrap:wrap; margin-top:4px;">
                <a id="openClientBtn" class="btn" href="#" target="_blank">Abrir Cliente</a>
                <button class="btn secondary" onclick="copyText(lastClientUrl, 'Link do cliente copiado!')">Copiar Link</button>
              </div>
            </div>
          </div>
        </div>

        <div class="card" style="display:flex; flex-direction:column; justify-content:space-between;">
          <div>
            <h2>Portal da Empresa / Loja (/parceiro)</h2>
            <p style="margin:0 0 12px; font-size:0.84rem; color:var(--muted);">
              Envie este link e o <strong>PIN da Loja</strong> para seus amigos da tabacaria acompanharem o faturamento, repasse e se precisa repor papel — sem acesso técnico.
            </p>
            <a id="partnerLink" class="link" href="/parceiro" target="_blank">/parceiro</a>
          </div>
          <div style="display:flex; gap:8px; flex-wrap:wrap; margin-top:14px;">
            <a id="openPartnerBtn" class="btn accent-btn" href="/parceiro" target="_blank">Abrir Portal Parceiro</a>
            <button class="btn secondary" onclick="copyText(lastPartnerUrl, 'Link do parceiro copiado!')">Copiar Link Parceiro</button>
          </div>
        </div>
      </div>
    </div>

    <!-- ABA 2: HISTÓRICO -->
    <div id="tabHistory" class="hidden" style="display:grid; gap:16px;">
      <div class="card">
        <h2 id="histTitle">Pedidos no período</h2>
        <div style="overflow-x:auto;">
          <table>
            <thead>
              <tr><th>Data</th><th>Serviço / Arquivo</th><th>Págs</th><th>Valor</th><th>Status</th><th>Contador / Ação</th></tr>
            </thead>
            <tbody id="jobsTable"></tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <h2>Desvios de Contador (Folhas fora do sistema)</h2>
        <div style="overflow-x:auto;">
          <table>
            <thead>
              <tr><th>Detectado em</th><th>Anterior</th><th>Atual</th><th>Fora</th><th>Obs</th></tr>
            </thead>
            <tbody id="devTable"></tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- ABA 3: CONFIGURAÇÕES -->
    <div id="tabSettings" class="hidden" style="display:grid; gap:16px;">
      <div class="card">
        <h2>Tarifas, Repasse &amp; Acessos</h2>
        <div class="row">
          <div class="field"><label>1ª Pág. Imprimir/Xerox (R$)</label><input id="sP1" type="number" step="0.05" min="0.01" /></div>
          <div class="field"><label>Pág. Extra (R$)</label><input id="sP2" type="number" step="0.05" min="0" /></div>
          <div class="field"><label>Digitalizar PDF/pág (R$)</label><input id="sPScan" type="number" step="0.05" min="0.01" /></div>
          <div class="field"><label>Repasse Loja (%)</label><input id="sShare" type="number" step="1" min="0" max="100" /></div>
        </div>
        <div class="row" style="margin-top:12px;">
          <div class="field"><label>PIN Técnico (/admin)</label><input id="sPin" type="text" /></div>
          <div class="field"><label>PIN da Loja (/parceiro)</label><input id="sPartnerPin" type="text" /></div>
        </div>
      </div>

      <div class="card">
        <h2>Gateway Pix (Estorno Automático)</h2>
        <div class="row">
          <div class="field">
            <label>Gateway Ativo</label>
            <select id="sPixMode" onchange="toggleGatewayBoxes()">
              <option value="MOCK">MOCK (Teste grátis / simulado)</option>
              <option value="MERCADO_PAGO">Mercado Pago PF/PJ (Estorno auto • ~0,99%)</option>
              <option value="INTER_PJ">Banco Inter PJ (API Pix v2 • Estorno auto • 0%)</option>
            </select>
          </div>
        </div>

        <div id="boxMP" class="gw-box hidden">
          <div class="row">
            <div class="field" style="flex:2;"><label>Access Token Mercado Pago (APP_USR-...)</label><input id="sMpToken" type="password" /></div>
            <div class="field"><label>E-mail padrão pagador</label><input id="sMpEmail" type="text" /></div>
          </div>
        </div>

        <div id="boxInter" class="gw-box hidden">
          <div class="row">
            <div class="field"><label>Inter Client ID</label><input id="sInterId" type="text" /></div>
            <div class="field"><label>Inter Client Secret</label><input id="sInterSecret" type="password" /></div>
            <div class="field"><label>Chave Pix PJ</label><input id="sInterKey" type="text" /></div>
          </div>
          <div class="row" style="margin-top:10px;">
            <div class="field"><label>Certificado (.crt)</label><input id="sInterCert" type="text" /></div>
            <div class="field"><label>Chave Privada (.key)</label><input id="sInterKeyFile" type="text" /></div>
          </div>
        </div>
      </div>

      <div class="card">
        <h2>Impressora &amp; Rede</h2>
        <div class="row">
          <div class="field"><label>Nome do Ponto</label><input id="sName" type="text" /></div>
          <div class="field"><label>ID da Máquina</label><input id="sId" type="text" /></div>
          <div class="field"><label>IP da Impressora</label><input id="sIp" type="text" /></div>
          <div class="field"><label>Community SNMP</label><input id="sComm" type="text" /></div>
        </div>
        <div class="row" style="margin-top:12px;">
          <div class="field">
            <label>Protocolo</label>
            <select id="sProto">
              <option value="ipp">IPP Porta 631 (PDF nativo)</option>
              <option value="raw9100">TCP 9100 (PDF puro)</option>
            </select>
          </div>
          <div class="field">
            <label>Contador Duplex</label>
            <select id="sDuplexMode">
              <option value="per_face">Por face (+2)</option>
              <option value="per_sheet">Por folha (+1)</option>
            </select>
          </div>
          <div class="field">
            <label>Keep-Alive Diurno (08h-23h)</label>
            <select id="sKeepAwake">
              <option value="0">Desligado (Bancada)</option>
              <option value="1">Ligado (Tabacaria 24/7)</option>
            </select>
          </div>
        </div>
        <div class="row" style="margin-top:12px;">
          <div class="field" style="flex:2;">
            <label>URL Pública Manual (vazio = Túnel automático ou Wi-Fi local)</label>
            <input id="sUrl" type="text" placeholder="Vazio = automático" />
          </div>
          <button class="btn" style="padding:11px 24px;" onclick="saveSettings()">Salvar Tudo</button>
        </div>
      </div>
    </div>
  </div>

  <div id="toast" class="toast">Salvo!</div>

  <script>
    let adminPin = sessionStorage.getItem("totem_admin_pin") || "";
    let autoTimer = null;
    let currentPeriod = "month";
    let lastDash = null;
    let lastClientUrl = "";
    let lastPartnerUrl = "";

    function brl(v) { return "R$ " + Number(v || 0).toFixed(2).replace(".", ","); }

    function showToast(msg, isErr = false) {
      const t = document.getElementById("toast");
      t.textContent = msg;
      t.style.background = isErr ? "#dc2626" : "#10b981";
      t.classList.add("show");
      setTimeout(() => t.classList.remove("show"), 2800);
    }

    function setAdminTab(tab) {
      document.getElementById("tabOverview").classList.toggle("hidden", tab !== "overview");
      document.getElementById("tabHistory").classList.toggle("hidden", tab !== "history");
      document.getElementById("tabSettings").classList.toggle("hidden", tab !== "settings");
      document.getElementById("navOverview").classList.toggle("active", tab === "overview");
      document.getElementById("navHistory").classList.toggle("active", tab === "history");
      document.getElementById("navSettings").classList.toggle("active", tab === "settings");
    }

    function setPeriod(p) {
      currentPeriod = p;
      document.querySelectorAll("#periodBar button").forEach(btn => {
        btn.classList.toggle("period-active", btn.dataset.p === p);
      });
      refreshAll();
    }

    function toggleGatewayBoxes() {
      const m = document.getElementById("sPixMode").value;
      document.getElementById("boxMP").classList.toggle("hidden", m !== "MERCADO_PAGO");
      document.getElementById("boxInter").classList.toggle("hidden", m !== "INTER_PJ");
    }

    async function apiAdmin(url, opts = {}) {
      opts.headers = Object.assign({ "X-Admin-Pin": adminPin }, opts.headers || {});
      const res = await fetch(url, opts);
      if (res.status === 401) { logout(); throw new Error("PIN inválido"); }
      return res;
    }

    async function doLogin() {
      const pin = document.getElementById("pinInput").value.trim();
      const err = document.getElementById("loginErr");
      err.textContent = "";
      const res = await fetch("/api/admin/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin }),
      });
      if (!res.ok) { err.textContent = "PIN incorreto."; return; }
      adminPin = pin;
      sessionStorage.setItem("totem_admin_pin", pin);
      showApp();
    }

    function logout() {
      adminPin = "";
      sessionStorage.removeItem("totem_admin_pin");
      if (autoTimer) clearInterval(autoTimer);
      document.getElementById("appBox").classList.add("hidden");
      document.getElementById("loginBox").classList.remove("hidden");
    }

    async function showApp() {
      document.getElementById("loginBox").classList.add("hidden");
      document.getElementById("appBox").classList.remove("hidden");
      await loadSettings();
      await refreshAll();
      if (autoTimer) clearInterval(autoTimer);
      autoTimer = setInterval(refreshAll, 4500);
    }

    async function loadSettings() {
      const res = await apiAdmin("/api/admin/settings");
      const s = await res.json();
      document.getElementById("hdrTitle").textContent = s.machine_name || "Totem Admin";
      document.getElementById("sName").value = s.machine_name;
      document.getElementById("sId").value = s.machine_id;
      document.getElementById("sIp").value = s.printer_ip;
      document.getElementById("sComm").value = s.snmp_community;
      document.getElementById("sP1").value = s.price_first_page;
      document.getElementById("sP2").value = s.price_extra_page;
      document.getElementById("sPScan").value = s.price_scan_page || "0.50";
      document.getElementById("sShare").value = s.revenue_share_pct;
      document.getElementById("sPin").value = s.admin_pin;
      document.getElementById("sPartnerPin").value = s.partner_pin || "0000";
      document.getElementById("sPixMode").value = s.pix_mode || "MOCK";
      document.getElementById("sMpToken").value = s.mp_access_token || "";
      document.getElementById("sMpEmail").value = s.mp_payer_email || "";
      document.getElementById("sInterId").value = s.inter_client_id || "";
      document.getElementById("sInterSecret").value = s.inter_client_secret || "";
      document.getElementById("sInterKey").value = s.inter_pix_key || "";
      document.getElementById("sInterCert").value = s.inter_cert_path || "certs/inter.crt";
      document.getElementById("sInterKeyFile").value = s.inter_key_path || "certs/inter.key";
      document.getElementById("sKeepAwake").value = s.keep_awake_enabled || "0";
      document.getElementById("sProto").value = s.print_protocol;
      document.getElementById("sDuplexMode").value = s.duplex_counter_mode;
      document.getElementById("sUrl").value = s.public_base_url;
      toggleGatewayBoxes();
    }

    async function saveSettings() {
      const body = {
        machine_name: document.getElementById("sName").value.trim(),
        machine_id: document.getElementById("sId").value.trim(),
        printer_ip: document.getElementById("sIp").value.trim(),
        snmp_community: document.getElementById("sComm").value.trim() || "public",
        price_first_page: document.getElementById("sP1").value,
        price_extra_page: document.getElementById("sP2").value,
        price_scan_page: document.getElementById("sPScan").value,
        revenue_share_pct: document.getElementById("sShare").value,
        admin_pin: document.getElementById("sPin").value.trim() || "1234",
        partner_pin: document.getElementById("sPartnerPin").value.trim() || "0000",
        pix_mode: document.getElementById("sPixMode").value,
        mp_access_token: document.getElementById("sMpToken").value.trim(),
        mp_payer_email: document.getElementById("sMpEmail").value.trim(),
        inter_client_id: document.getElementById("sInterId").value.trim(),
        inter_client_secret: document.getElementById("sInterSecret").value.trim(),
        inter_pix_key: document.getElementById("sInterKey").value.trim(),
        inter_cert_path: document.getElementById("sInterCert").value.trim(),
        inter_key_path: document.getElementById("sInterKeyFile").value.trim(),
        keep_awake_enabled: document.getElementById("sKeepAwake").value,
        print_protocol: document.getElementById("sProto").value,
        duplex_counter_mode: document.getElementById("sDuplexMode").value,
        public_base_url: document.getElementById("sUrl").value.trim(),
      };
      const res = await apiAdmin("/api/admin/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (res.ok) {
        adminPin = body.admin_pin;
        sessionStorage.setItem("totem_admin_pin", adminPin);
        document.getElementById("hdrTitle").textContent = body.machine_name || "Totem Admin";
        showToast("Configurações salvas!");
        refreshAll();
      }
    }

    async function printTestPage() {
      const btn = document.getElementById("btnTestPage");
      btn.disabled = true; btn.textContent = "Imprimindo teste...";
      try {
        const res = await apiAdmin("/api/admin/test-page", { method: "POST" });
        const d = await res.json();
        if (!res.ok || !d.ok) {
          showToast(d.detail || d.message || "Falha ao imprimir teste", true);
        } else {
          showToast(`Página de teste OK! (${d.count_before} → ${d.count_after})`);
        }
        refreshAll();
      } catch (e) {
        showToast("Erro: " + e.message, true);
      } finally {
        btn.disabled = false; btn.textContent = "Imprimir Página de Teste";
      }
    }

    async function copyWhatsAppReport() {
      if (!lastDash) return;
      const r = lastDash.report;
      const s = r.summary;
      const txt = [
        `*Fechamento ${lastDash.machine_name}*`,
        `Período: ${r.period_label}`,
        `Pedidos concluídos: ${s.completed_jobs}`,
        `Páginas faturadas: ${s.billed_pages}`,
        `Receita bruta: ${brl(s.gross_revenue)}`,
        `Repasse loja (${s.revenue_share_pct}%): ${brl(s.partner_share)}`,
        `Folhas manutenção/teste: ${s.maintenance_pages}`,
      ].join("\n");
      copyText(txt, "Resumo pro WhatsApp copiado!");
    }

    async function exportCSV() {
      try {
        const res = await apiAdmin(`/api/admin/export-csv?period=${encodeURIComponent(currentPeriod)}`);
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `fechamento_${currentPeriod}.csv`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        showToast("CSV baixado!");
      } catch (e) {
        showToast("Erro ao exportar CSV", true);
      }
    }

    async function toggleMaintenance(enable) {
      const reason = document.getElementById("maintReason").value;
      await apiAdmin("/api/admin/maintenance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enable, reason }),
      });
      showToast(enable ? "Modo manutenção ativado" : "Totem liberado novamente");
      refreshAll();
    }

    async function retryRefund(jobId) {
      const res = await apiAdmin(`/api/admin/jobs/${jobId}/retry-refund`, { method: "POST" });
      const d = await res.json();
      showToast(d.message || "Concluído", !d.ok);
      refreshAll();
    }

    async function copyText(txt, msg) {
      if (!txt) return;
      try { await navigator.clipboard.writeText(txt); showToast(msg); } catch (_) {}
    }

    async function refreshAll() {
      try {
        const res = await apiAdmin(`/api/admin/dashboard?period=${encodeURIComponent(currentPeriod)}`);
        const d = await res.json();
        lastDash = d;
        const snap = d.snapshot || {};
        const s = d.report.summary;

        document.getElementById("hdrTitle").textContent = d.machine_name || "Totem Admin";
        document.getElementById("hdrModel").textContent = snap.model || "Sem resposta SNMP";
        document.getElementById("periodTitle").textContent = `Fechamento — ${d.report.period_label}`;
        document.getElementById("histTitle").textContent = `Pedidos — ${d.report.period_label}`;

        const banners = [];
        if (d.low_supply_alerts && d.low_supply_alerts.length) {
          banners.push("Suprimento baixo: " + d.low_supply_alerts.join(" • "));
        }
        if (s.refund_error_count > 0) {
          banners.push(`${s.refund_error_count} estorno(s) aguardando reenvio no Histórico`);
        }
        const ab = document.getElementById("alertBanner");
        if (banners.length) {
          ab.textContent = "Atenção: " + banners.join(" | ");
          ab.classList.remove("hidden");
        } else {
          ab.classList.add("hidden");
        }

        const tb = document.getElementById("tunnelBadge");
        if (d.tunnel_url) {
          tb.className = "pill ok"; tb.innerHTML = '<span class="dot"></span>HTTPS Público';
        } else {
          tb.className = "pill warn"; tb.innerHTML = `<span class="dot"></span>${d.tunnel_status}`;
        }

        const b = document.getElementById("hdrBadge");
        if (d.machine_mode === "MAINTENANCE") {
          b.className = "pill warn"; b.innerHTML = '<span class="dot"></span>MANUTENÇÃO';
        } else if (d.printing_busy) {
          b.className = "pill warn"; b.innerHTML = '<span class="dot"></span>IMPRIMINDO';
        } else if (snap.can_accept_job) {
          b.className = "pill ok"; b.innerHTML = `<span class="dot"></span>ONLINE • ${d.pix_mode}`;
        } else {
          b.className = "pill err"; b.innerHTML = '<span class="dot"></span>BLOQUEADA';
        }

        document.getElementById("mStatus").textContent = snap.online ? snap.status : "offline";
        document.getElementById("mCounter").textContent = snap.life_count ?? "-";
        document.getElementById("mFlags").textContent =
          (snap.error_flags && snap.error_flags.length) ? "Flags: " + snap.error_flags.join(", ") : "";
        document.getElementById("mAlerts").textContent =
          (snap.critical_alerts && snap.critical_alerts.length) ? "Alertas: " + snap.critical_alerts.join(" | ") : "";

        const sbox = document.getElementById("suppliesBox");
        sbox.innerHTML = "";
        if (snap.supplies) {
          for (const [k, v] of Object.entries(snap.supplies)) {
            if (v === null) continue;
            sbox.innerHTML += `
              <div class="supply">
                <div class="supply-head"><span>${k}</span><strong>${v}%</strong></div>
                <div class="bar-bg"><div class="bar-fill ${v <= 15 ? "low" : ""}" style="width:${v}%"></div></div>
              </div>`;
          }
        }

        const mActive = Boolean(d.active_maintenance);
        document.getElementById("maintOff").classList.toggle("hidden", mActive);
        document.getElementById("maintOn").classList.toggle("hidden", !mActive);
        if (mActive) {
          const m = d.active_maintenance;
          document.getElementById("maintInfo").textContent =
            `${m.reason} • Início: ${m.start_counter ?? "-"}`;
        }

        lastClientUrl = d.client_url;
        lastPartnerUrl = d.partner_url;
        document.getElementById("qrSvg").innerHTML = d.qr_svg;
        const link = document.getElementById("clientLink");
        link.href = d.client_url; link.textContent = d.client_url;
        document.getElementById("openClientBtn").href = d.client_url;

        const plink = document.getElementById("partnerLink");
        plink.href = d.partner_url; plink.textContent = d.partner_url;
        document.getElementById("openPartnerBtn").href = d.partner_url;

        document.getElementById("tunnelHint").textContent = d.tunnel_url
          ? "Funciona no Wi-Fi e no 4G/5G."
          : "Acesso via Wi-Fi local da rede.";

        document.getElementById("fPages").textContent = s.billed_pages;
        document.getElementById("fGross").textContent = brl(s.gross_revenue);
        document.getElementById("fShare").textContent = `${brl(s.partner_share)} (${s.revenue_share_pct}%)`;
        document.getElementById("fNet").textContent = brl(s.net_owner);
        document.getElementById("fMaint").textContent = s.maintenance_pages;
        document.getElementById("fDev").textContent = s.deviation_pages;

        const jt = document.getElementById("jobsTable");
        jt.innerHTML = d.report.recent_jobs.map(j => {
          const retryBtn = (j.status === "REFUND_ERROR")
            ? ` <button class="btn danger-btn mini" onclick="retryRefund('${j.id}')">Reenviar</button>`
            : "";
          const counterCol = (j.job_type === "SCAN_PDF")
            ? "PDF Digital"
            : `${j.count_before ?? "-"} → ${j.count_after ?? "-"}`;
          return `
            <tr>
              <td>${j.created_at}</td>
              <td><strong>[${j.job_type}]</strong> ${j.filename}</td>
              <td>${j.total_billable_pages}${j.duplex ? " (D)" : ""}</td>
              <td>${brl(j.amount)}</td>
              <td title="${j.message || ""}">${j.status}</td>
              <td>${counterCol}${retryBtn}</td>
            </tr>`;
        }).join("") || "<tr><td colspan='6' style='color:var(--muted)'>Nenhum pedido neste período.</td></tr>";

        const dt = document.getElementById("devTable");
        dt.innerHTML = d.report.recent_deviations.map(x => `
          <tr>
            <td>${x.detected_at}</td>
            <td>${x.prev_counter}</td>
            <td>${x.new_counter}</td>
            <td style="color:#f87171;font-weight:700;">+${x.delta_pages}</td>
            <td>${x.note}</td>
          </tr>
        `).join("") || "<tr><td colspan='5' style='color:var(--muted)'>Nenhum desvio neste período.</td></tr>";
      } catch (e) {
        console.error(e);
      }
    }

    if (adminPin) showApp();
  </script>
</body>
</html>
"""

PARTNER_HTML = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="theme-color" content="#090b10" />
  <link rel="manifest" href="/manifest-parceiro.json" />
  <title>Portal da Loja — Meu Totem</title>
  <style>
    :root {
      --bg: #090b10;
      --card: #12161f;
      --surface: #181e2a;
      --border: rgba(255, 255, 255, 0.08);
      --border-strong: rgba(255, 255, 255, 0.16);
      --text: #f3f6fc;
      --muted: #8f9bb3;
      --accent: #3b82f6;
      --green: #10b981;
      --amber: #f59e0b;
      --red: #ef4444;
    }

    * { box-sizing: border-box; }
    body {
      margin: 0; min-height: 100vh; padding: 18px 14px 40px;
      font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at top center, #112420 0%, var(--bg) 52%);
      color: var(--text);
    }

    .wrap { max-width: 780px; margin: 0 auto; display: grid; gap: 16px; }
    .card {
      background: var(--card); border: 1px solid var(--border);
      border-radius: 16px; padding: 18px; box-shadow: 0 10px 28px rgba(0, 0, 0, 0.3);
    }

    .topbar {
      display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;
    }
    h1 { margin: 0; font-size: 1.2rem; font-weight: 700; }
    h2 {
      margin: 0 0 12px; font-size: 0.85rem; font-weight: 700; color: var(--muted);
      text-transform: uppercase; letter-spacing: 0.04em;
    }

    .status-hero {
      border-radius: 14px; padding: 16px 18px; border: 1px solid;
      display: flex; align-items: center; gap: 14px;
    }
    .status-hero.ok { background: rgba(16, 185, 129, 0.12); border-color: rgba(16, 185, 129, 0.35); color: #34d399; }
    .status-hero.warn { background: rgba(245, 158, 11, 0.12); border-color: rgba(245, 158, 11, 0.35); color: #fbbf24; }
    .status-hero.err { background: rgba(239, 68, 68, 0.12); border-color: rgba(239, 68, 68, 0.35); color: #f87171; }
    .status-hero .title { font-size: 1rem; font-weight: 700; color: var(--text); }
    .status-hero .detail { font-size: 0.84rem; color: #cbd5e1; margin-top: 2px; }

    .nav {
      display: inline-flex; gap: 5px; flex-wrap: wrap;
      background: var(--card); border: 1px solid var(--border); padding: 5px; border-radius: 12px; width: fit-content;
    }
    .nav-btn {
      background: transparent; color: var(--muted); border: none; border-radius: 8px;
      padding: 8px 14px; font-size: 0.84rem; font-weight: 600; cursor: pointer;
    }
    .nav-btn.active { background: var(--green); color: #fff; }

    .grid-kpi { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; }
    .kpi { background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 15px; }
    .kpi.highlight {
      background: linear-gradient(135deg, rgba(16, 185, 129, 0.16), rgba(16, 185, 129, 0.04));
      border-color: rgba(16, 185, 129, 0.4);
    }
    .kpi .k { font-size: 0.76rem; color: var(--muted); font-weight: 600; }
    .kpi .v { font-size: 1.45rem; font-weight: 800; margin-top: 6px; font-variant-numeric: tabular-nums; }

    .field { display: flex; flex-direction: column; gap: 6px; }
    label { font-size: 0.8rem; color: var(--muted); font-weight: 600; }
    input {
      background: var(--surface); border: 1px solid var(--border-strong);
      border-radius: 10px; color: var(--text); padding: 11px 12px; font-size: 0.95rem; outline: none;
    }
    .btn {
      background: var(--green); color: #fff; border: none; border-radius: 10px;
      padding: 10px 16px; font-size: 0.88rem; font-weight: 700; cursor: pointer;
    }
    .btn.secondary { background: var(--surface); color: var(--text); border: 1px solid var(--border-strong); font-weight: 600; }

    table { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
    th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-size: 0.74rem; text-transform: uppercase; letter-spacing: 0.04em; }
    .tag { display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 0.74rem; font-weight: 700; }
    .tag.ok { background: rgba(16, 185, 129, 0.14); color: #34d399; }
    .tag.warn { background: rgba(245, 158, 11, 0.14); color: #fbbf24; }

    .hidden { display: none !important; }
  </style>
</head>
<body>
  <div id="loginBox" class="wrap" style="max-width: 360px; margin-top: 72px;">
    <div class="card">
      <h1 style="margin-bottom:4px;">Portal da Loja</h1>
      <p style="margin:0 0 18px; font-size:0.84rem; color:var(--muted);">Acompanhe seus ganhos e o status do totem (PIN inicial: 0000)</p>
      <div class="field">
        <label for="pinInput">PIN da Loja</label>
        <input id="pinInput" type="password" inputmode="numeric" placeholder="••••" onkeydown="if(event.key==='Enter') doLogin()" />
      </div>
      <button class="btn" style="width:100%; margin-top:14px; padding:12px;" onclick="doLogin()">Entrar</button>
      <div id="loginErr" style="color:#f87171; font-size:0.83rem; margin-top:10px; text-align:center;"></div>
    </div>
  </div>

  <div id="appBox" class="wrap hidden">
    <div class="topbar">
      <div>
        <h1 id="storeName">Meu Totem</h1>
        <div style="font-size:0.8rem; color:var(--muted);" id="periodLabel">Resumo de ganhos</div>
      </div>
      <div style="display:flex; gap:8px;">
        <button class="btn secondary" onclick="refreshPartner()">Atualizar</button>
        <button class="btn secondary" onclick="logout()">Sair</button>
      </div>
    </div>

    <div id="statusHero" class="status-hero ok">
      <div id="statusIcon"></div>
      <div>
        <div class="title" id="statusTitle">Verificando...</div>
        <div class="detail" id="statusDetail"></div>
      </div>
    </div>

    <div class="nav" id="periodBar">
      <button class="nav-btn" data-p="today" onclick="setPeriod('today')">Hoje</button>
      <button class="nav-btn active" data-p="month" onclick="setPeriod('month')">Este Mês</button>
      <button class="nav-btn" data-p="prev_month" onclick="setPeriod('prev_month')">Mês Passado</button>
      <button class="nav-btn" data-p="all" onclick="setPeriod('all')">Tudo</button>
    </div>

    <div class="grid-kpi">
      <div class="kpi highlight">
        <div class="k" id="shareLabel">Seu Repasse</div>
        <div class="v" id="pShare" style="color:#34d399;">R$ 0,00</div>
      </div>
      <div class="kpi">
        <div class="k">Total Vendido no Ponto</div>
        <div class="v" id="pGross">R$ 0,00</div>
      </div>
      <div class="kpi">
        <div class="k">Folhas / Páginas Pagas</div>
        <div class="v" id="pPages">0</div>
      </div>
      <div class="kpi">
        <div class="k">Atendimentos Concluídos</div>
        <div class="v" id="pJobs">0</div>
      </div>
    </div>

    <div class="card">
      <h2>Últimos Atendimentos no Ponto</h2>
      <div style="overflow-x:auto;">
        <table>
          <thead>
            <tr><th>Data / Hora</th><th>Serviço</th><th>Págs</th><th>Valor</th><th>Status</th></tr>
          </thead>
          <tbody id="partnerJobs"></tbody>
        </table>
      </div>
    </div>
  </div>

  <script>
    let partnerPin = sessionStorage.getItem("totem_partner_pin") || "";
    let currentPeriod = "month";
    let timer = null;

    function brl(v) { return "R$ " + Number(v || 0).toFixed(2).replace(".", ","); }

    async function doLogin() {
      const pin = document.getElementById("pinInput").value.trim();
      const err = document.getElementById("loginErr");
      err.textContent = "";
      const res = await fetch("/api/partner/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin }),
      });
      if (!res.ok) { err.textContent = "PIN incorreto."; return; }
      partnerPin = pin;
      sessionStorage.setItem("totem_partner_pin", pin);
      showApp();
    }

    function logout() {
      partnerPin = "";
      sessionStorage.removeItem("totem_partner_pin");
      if (timer) clearInterval(timer);
      document.getElementById("appBox").classList.add("hidden");
      document.getElementById("loginBox").classList.remove("hidden");
    }

    function setPeriod(p) {
      currentPeriod = p;
      document.querySelectorAll("#periodBar button").forEach(btn => {
        btn.classList.toggle("active", btn.dataset.p === p);
      });
      refreshPartner();
    }

    async function showApp() {
      document.getElementById("loginBox").classList.add("hidden");
      document.getElementById("appBox").classList.remove("hidden");
      await refreshPartner();
      if (timer) clearInterval(timer);
      timer = setInterval(refreshPartner, 6000);
    }

    async function refreshPartner() {
      try {
        const res = await fetch(`/api/partner/dashboard?period=${encodeURIComponent(currentPeriod)}`, {
          headers: { "X-Partner-Pin": partnerPin },
        });
        if (res.status === 401) { logout(); return; }
        const d = await res.json();

        document.getElementById("storeName").textContent = d.machine_name;
        document.getElementById("periodLabel").textContent = `Portal da Loja • ${d.period_label}`;

        const st = d.friendly_status;
        const hero = document.getElementById("statusHero");
        hero.className = `status-hero ${st.level}`;
        document.getElementById("statusTitle").textContent = st.title;
        document.getElementById("statusDetail").textContent = st.detail;
        document.getElementById("statusIcon").innerHTML = (st.level === "ok")
          ? `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"/><polyline points="8 12.5 11 15.5 16.5 9.5"/></svg>`
          : `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`;

        const s = d.summary;
        document.getElementById("shareLabel").textContent = `Seu Repasse (${s.revenue_share_pct}%)`;
        document.getElementById("pShare").textContent = brl(s.partner_share);
        document.getElementById("pGross").textContent = brl(s.gross_revenue);
        document.getElementById("pPages").textContent = s.billed_pages;
        document.getElementById("pJobs").textContent = s.completed_jobs;

        const tb = document.getElementById("partnerJobs");
        tb.innerHTML = d.recent_jobs.map(j => `
          <tr>
            <td>${j.created_at}</td>
            <td>${j.service}</td>
            <td>${j.pages}</td>
            <td>${brl(j.amount)}</td>
            <td><span class="tag ${j.is_ok ? "ok" : "warn"}">${j.status}</span></td>
          </tr>
        `).join("") || "<tr><td colspan='5' style='color:var(--muted)'>Nenhum atendimento neste período.</td></tr>";
      } catch (e) {
        console.error(e);
      }
    }

    if (partnerPin) showApp();
  </script>
</body>
</html>
"""