let currentJob = null;
let pollTimer = null;
let blockedPollTimer = null;
let recalcTimer = null;
let recalcChain = Promise.resolve(true);
let publicStatus = { supports_color: false, price_first_page: 0, price_extra_page: 0, price_color_first_page: 0, price_color_extra_page: 0, price_scan_page: 0 };
let deferredInstallPrompt = null;
const ACTIVE_JOB_KEY = "totem_active_job_id";
const THEME_KEY = "printfacil_theme";

function brl(v) { return "R$ " + Number(v || 0).toFixed(2).replace(".", ","); }

// --- Tema Escuro / Claro (padrão escuro, salvo em localStorage) ---
function applyTheme(theme) {
  const isLight = theme === "light";
  if (isLight) {
    document.documentElement.setAttribute("data-theme", "light");
  } else {
    document.documentElement.removeAttribute("data-theme");
  }
  const ico = document.getElementById("themeIcon");
  if (ico) ico.textContent = isLight ? "🌙" : "☀️";
  const meta = document.getElementById("metaThemeColor");
  if (meta) meta.setAttribute("content", isLight ? "#F8FAFC" : "#0B0F14");
}

function initTheme() {
  let saved = "dark";
  try { saved = localStorage.getItem(THEME_KEY) || "dark"; } catch (_) {}
  applyTheme(saved);
}

function toggleTheme() {
  const isLight = document.documentElement.getAttribute("data-theme") === "light";
  const next = isLight ? "dark" : "light";
  try { localStorage.setItem(THEME_KEY, next); } catch (_) {}
  applyTheme(next);
}

initTheme();

// --- PWA Service Worker & Instalação ---
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
  });
}

function isStandaloneMode() {
  return window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
}

function isIosSafari() {
  const ua = navigator.userAgent || "";
  return /iPhone|iPad|iPod/i.test(ua) && !/CriOS|FxiOS/i.test(ua);
}

window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  deferredInstallPrompt = e;
  if (!isStandaloneMode() && !localStorage.getItem("totem_pwa_dismissed")) {
    document.getElementById("pwaInstallBar").classList.remove("hidden");
  }
});

window.addEventListener("appinstalled", () => {
  deferredInstallPrompt = null;
  document.getElementById("pwaInstallBar").classList.add("hidden");
});

function initIosInstallHint() {
  if (isStandaloneMode() || localStorage.getItem("totem_pwa_dismissed")) return;
  if (isIosSafari()) {
    document.getElementById("pwaBarText").innerHTML =
      '<strong>Instalar App no iPhone</strong>Toque em <strong>Compartilhar ↑</strong> → <strong>Adicionar à Tela de Início</strong>';
    document.getElementById("btnPwaInstall").classList.add("hidden");
    document.getElementById("pwaInstallBar").classList.remove("hidden");
  }
}

async function triggerPwaInstall() {
  if (!deferredInstallPrompt) return;
  deferredInstallPrompt.prompt();
  try { await deferredInstallPrompt.userChoice; } catch (_) {}
  deferredInstallPrompt = null;
  document.getElementById("pwaInstallBar").classList.add("hidden");
}

function dismissPwaBar() {
  localStorage.setItem("totem_pwa_dismissed", "1");
  document.getElementById("pwaInstallBar").classList.add("hidden");
}

// --- Persistência de Pedido Mobile (?job= + localStorage) ---
function persistActiveJob(jobId) {
  if (!jobId) return;
  try { localStorage.setItem(ACTIVE_JOB_KEY, jobId); } catch (_) {}
  try {
    const u = new URL(window.location.href);
    u.searchParams.set("job", jobId);
    u.searchParams.delete("shared");
    u.searchParams.delete("share_err");
    window.history.replaceState({}, "", u.toString());
  } catch (_) {}
}

function clearActiveJob() {
  try { localStorage.removeItem(ACTIVE_JOB_KEY); } catch (_) {}
  try {
    const u = new URL(window.location.href);
    u.searchParams.delete("job");
    u.searchParams.delete("shared");
    u.searchParams.delete("share_err");
    window.history.replaceState({}, "", u.toString());
  } catch (_) {}
}

function setStep(num) {
  for (let i = 1; i <= 3; i++) {
    const el = document.getElementById("st" + i);
    if (!el) continue;
    el.classList.remove("active", "done");
    if (i < num) el.classList.add("done");
    else if (i === num) el.classList.add("active");
  }
}

function stopBlockedAutoRefresh() {
  if (blockedPollTimer) {
    clearInterval(blockedPollTimer);
    blockedPollTimer = null;
  }
}

function ensureBlockedAutoRefresh() {
  if (!blockedPollTimer) {
    blockedPollTimer = setInterval(() => {
      if (!currentJob) loadPublicStatus();
      else stopBlockedAutoRefresh();
    }, 5000);
  }
}

function showOnly(id) {
  if (id !== "blockedCard") stopBlockedAutoRefresh();
  for (const el of ["blockedCard", "stepUpload", "stepScanMore", "stepConfig", "stepPix", "stepStatus"]) {
    document.getElementById(el).classList.toggle("hidden", el !== id);
  }
  if (id === "stepUpload" || id === "stepScanMore" || id === "stepConfig") setStep(1);
  else if (id === "stepPix") setStep(2);
  else if (id === "stepStatus") setStep(3);
}

function onFilePick(inputId, dzId, titleId, subId, previewId) {
  const f = document.getElementById(inputId).files[0];
  const dz = document.getElementById(dzId);
  const prev = previewId ? document.getElementById(previewId) : null;
  const icon = previewId ? document.getElementById("dzDocIcon") : null;
  if (f) {
    dz.classList.add("has-file");
    document.getElementById(titleId).textContent = f.name;
    const kb = Math.max(1, Math.round(f.size / 1024));
    document.getElementById(subId).textContent =
      kb > 1024 ? `${(kb / 1024).toFixed(1)} MB • Pronto para enviar` : `${kb} KB • Pronto para enviar`;
    if (prev && icon) {
      if (f.type && f.type.startsWith("image/")) {
        prev.src = URL.createObjectURL(f);
        prev.classList.remove("hidden");
        icon.classList.add("hidden");
      } else {
        prev.classList.add("hidden");
        icon.classList.remove("hidden");
      }
    }
  } else {
    dz.classList.remove("has-file");
    if (prev && icon) {
      prev.classList.add("hidden");
      icon.classList.remove("hidden");
    }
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
  const allowFlatbed = Boolean(publicStatus.allow_flatbed);
  const srcWrap = document.getElementById("scanSourceWrap");
  const srcEl = document.getElementById("scanSource");
  if (!allowFlatbed) {
    srcEl.value = "Feeder";
    srcWrap.classList.add("hidden");
  } else {
    srcWrap.classList.remove("hidden");
  }
  const source = allowFlatbed ? srcEl.value : "Feeder";
  const showColor = (mode === "SCAN_PDF") || Boolean(publicStatus.supports_color);
  document.getElementById("scanColorWrap").classList.toggle("hidden", !showColor);
  document.getElementById("scanDuplexWrap").classList.toggle("hidden", source !== "Feeder");
  document.getElementById("scanPresenceWrap").classList.toggle("hidden", !publicStatus.require_scan_code);
  if (!allowFlatbed) {
    document.getElementById("scanTip").textContent =
      "Coloque folhas A4 soltas e sem grampos no alimentador superior (texto para cima). Para RG/CNH ou plastificados, use a opção RG / CNH.";
  } else {
    document.getElementById("scanTip").textContent = (source === "Feeder")
      ? "Coloque as folhas viradas para cima no alimentador superior e toque em Ler Folha Agora."
      : "Levante a tampa, coloque a folha virada para baixo no vidro, feche e toque em Ler Folha Agora.";
  }
}

async function loadPublicStatus() {
  try {
    const res = await fetch("/api/public/status");
    const d = await res.json();
    publicStatus = d;
    document.getElementById("machineName").textContent = d.machine_name;
    const p1 = brl(d.price_first_page);
    const p2 = brl(d.price_extra_page);
    const ps = brl(d.price_scan_page);
    if (d.supports_color) {
      const pc1 = brl(d.price_color_first_page);
      document.getElementById("priceHint").textContent = `P&B ${p1} • Cor ${pc1} • Digitalizar ${ps}`;
    } else {
      document.getElementById("priceHint").textContent = `Imprimir ${p1} (+${p2}) • Digitalizar ${ps}`;
    }

    const b = document.getElementById("statusBadge");
    if (d.available) {
      stopBlockedAutoRefresh();
      b.className = "pill ok";
      b.innerHTML = d.supports_color
        ? '<span class="dot"></span>Pronta • Cor'
        : '<span class="dot"></span>Pronta';
      if (!currentJob) showOnly("stepUpload");
    } else {
      b.className = d.maintenance_mode ? "pill warn" : "pill err";
      b.innerHTML = d.maintenance_mode
        ? '<span class="dot"></span>Manutenção'
        : '<span class="dot"></span>Indisponível';
      if (!currentJob) {
        document.getElementById("blockedTitle").textContent = d.maintenance_mode
          ? "Totem em manutenção"
          : "Totem indisponível agora";
        document.getElementById("blockedReason").textContent = d.reason;
        showOnly("blockedCard");
        ensureBlockedAutoRefresh();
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
  if (/\.(doc|docx|xls|xlsx|ppt|pptx)$/i.test(f.name || "")) {
    err.textContent = "Envie em PDF ou foto (no Word/Docs, use Salvar como PDF).";
    return;
  }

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
  const allowFlatbed = Boolean(publicStatus.allow_flatbed);
  const source = !allowFlatbed ? "Feeder" : (append ? "Platen" : document.getElementById("scanSource").value);
  const allowColor = (mode === "SCAN_PDF") || Boolean(publicStatus.supports_color);
  const color = allowColor ? document.getElementById("scanColor").value : "Grayscale8";
  const adf_duplex = (source === "Feeder") && document.getElementById("scanAdfDuplex").checked;
  const presence_code = (document.getElementById("scanPresenceCode")?.value || "").trim();

  const btn = document.getElementById(append ? "btnScanAdd" : "btnStartScan");
  const err = document.getElementById(append ? "scanMoreErr" : "uploadErr");
  const oldTxt = btn.textContent;
  err.textContent = "";
  if (!append && publicStatus.require_scan_code && presence_code.length !== 4) {
    err.textContent = "Digite o código de 4 dígitos exibido na tela do totem.";
    return;
  }
  btn.disabled = true;
  btn.textContent = "Escaneando na máquina...";

  try {
    const res = await fetch("/api/jobs/scan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode, source, color, adf_duplex, presence_code,
        job_id: append && currentJob ? currentJob.id : null,
      }),
    });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || "Falha ao escanear");
    currentJob = d;
    persistActiveJob(d.id);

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

function updateColorButtonsUI(mode) {
  const norm = (mode === "color" && publicStatus.supports_color) ? "color" : "bw";
  document.getElementById("cfgColorMode").value = norm;
  const bBw = document.getElementById("btnColorBw");
  const bRgb = document.getElementById("btnColorRgb");
  bBw.classList.toggle("active", norm === "bw");
  bRgb.classList.toggle("active-color", norm === "color");
  bRgb.classList.toggle("active", false);
}

function setColorMode(mode) {
  updateColorButtonsUI(mode);
  recalcQuote();
}

function openConfig(job) {
  currentJob = job;
  persistActiveJob(job.id);
  const isScanOnly = job.job_type === "SCAN_PDF";
  document.getElementById("cfgFilename").textContent = job.filename;
  document.getElementById("cfgOrigInfo").textContent =
    `${job.orig_pages} ${job.orig_pages === 1 ? "página detectada" : "páginas detectadas"}`;
  document.getElementById("cfgRange").value = job.page_range || "";
  document.getElementById("cfgCopies").value = job.copies || 1;
  document.getElementById("cfgCopiesDisp").textContent = job.copies || 1;
  document.getElementById("cfgDuplex").checked = Boolean(job.duplex);

  const lowWarn = document.getElementById("cfgLowResWarn");
  if (job.low_res_warning) {
    lowWarn.textContent = "⚠️ " + job.low_res_warning;
    lowWarn.classList.remove("hidden");
  } else {
    lowWarn.classList.add("hidden");
  }

  const showColorChoice = !isScanOnly && Boolean(publicStatus.supports_color);
  document.getElementById("colorModeWrap").classList.toggle("hidden", !showColorChoice);
  if (showColorChoice) {
    document.getElementById("lblPriceBw").textContent =
      `${brl(publicStatus.price_first_page)} (+${brl(publicStatus.price_extra_page)})`;
    document.getElementById("lblPriceColor").textContent =
      `${brl(publicStatus.price_color_first_page)} (+${brl(publicStatus.price_color_extra_page)})`;
    updateColorButtonsUI(job.color_mode || "color");
  } else {
    updateColorButtonsUI("bw");
  }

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
    const modeTag = (job.color_mode === "color") ? " • Colorido" : (publicStatus.supports_color ? " • P&B" : "");
    document.getElementById("cfgPagesInfo").textContent =
      `${tot} ${tot === 1 ? "página" : "páginas"} (${job.selected_pages} × ${job.copies})${modeTag}`;
  }
  document.getElementById("cfgAmount").textContent = brl(job.amount);
}

// Em fila: a última escolha do cliente é sempre a última a chegar no servidor
function recalcQuote() {
  clearTimeout(recalcTimer);
  recalcTimer = null;
  recalcChain = recalcChain.then(sendQuote, sendQuote);
  return recalcChain;
}

async function sendQuote() {
  if (!currentJob || currentJob.job_type === "SCAN_PDF") return true;
  const err = document.getElementById("cfgErr");
  err.textContent = "";
  const body = {
    page_range: document.getElementById("cfgRange").value.trim(),
    copies: parseInt(document.getElementById("cfgCopies").value, 10) || 1,
    duplex: document.getElementById("cfgDuplex").checked,
    color_mode: document.getElementById("cfgColorMode").value || "bw",
  };
  try {
    const res = await fetch(`/api/jobs/${currentJob.id}/configure`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const d = await res.json();
    if (!res.ok) {
      err.textContent = d.detail || "Configuração inválida";
      return false;
    }
    updateQuoteUI(d);
    return true;
  } catch (_) {
    err.textContent = "Falha de rede ao recalcular. Tente novamente.";
    return false;
  }
}

function openPixStep(d) {
  currentJob = d;
  persistActiveJob(d.id);
  document.getElementById("pixAmount").textContent = brl(d.amount);
  document.getElementById("pixCode").textContent = d.pix_code || "";
  document.getElementById("pixQrSvg").innerHTML = d.pix_qr_svg || "";

  const isMock = (d.pix_mode || "").toUpperCase() === "MOCK";
  const mockBtn = document.getElementById("btnMockPay");
  mockBtn.classList.toggle("hidden", !isMock);
  mockBtn.disabled = false;
  mockBtn.textContent = "Simular Pagamento (Modo Teste)";
  document.getElementById("pixWaitText").textContent = isMock
    ? "Modo Teste ativo — use o botão azul acima."
    : "Assim que o banco confirmar, libera na hora!";

  showOnly("stepPix");
  startPolling();
}

async function gerarPix() {
  if (!currentJob) return;
  const btn = document.getElementById("btnPix");
  const err = document.getElementById("cfgErr");
  const oldTxt = btn.textContent;
  err.textContent = "";
  btn.disabled = true; btn.textContent = "Gerando Pix...";
  try {
    // Garante que páginas, cópias e cor da tela são as que serão cobradas
    if (!(await recalcQuote())) return;
    const res = await fetch(`/api/jobs/${currentJob.id}/pix`, { method: "POST" });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || "Não foi possível gerar o Pix");
    openPixStep(d);
  } catch (e) {
    err.textContent = e.message;
  } finally {
    btn.disabled = false; btn.textContent = oldTxt;
  }
}

function fallbackCopyText(txt) {
  const ta = document.createElement("textarea");
  ta.value = txt;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.top = "-9999px";
  document.body.appendChild(ta);
  ta.focus();
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (_) { ok = false; }
  ta.remove();
  return ok;
}

async function copyPix() {
  const txt = (document.getElementById("pixCode").textContent || "").trim();
  const btn = document.getElementById("btnCopyPix");
  if (!txt) return;
  let copied = false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(txt);
      copied = true;
    }
  } catch (_) {}
  if (!copied) copied = fallbackCopyText(txt);
  if (copied) {
    btn.textContent = "Código Pix copiado ✓";
    setTimeout(() => btn.textContent = "Copiar código Pix", 3000);
  } else {
    alert("Selecione e copie o código Pix exibido na tela.");
  }
}

function showApprovedImmediate(jobType) {
  showOnly("stepStatus");
  document.getElementById("stVisual").innerHTML = '<div class="spinner"></div>';
  document.getElementById("stTitle").textContent = (jobType === "SCAN_PDF")
    ? "Pagamento aprovado — preparando seu PDF..."
    : "Pagamento aprovado — preparando impressão...";
  document.getElementById("stMsg").textContent = (jobType === "SCAN_PDF")
    ? "Preparando o download do seu PDF digital."
    : "Enviando documento para a impressora. Aguarde na bandeja!";
  document.getElementById("btnDownloadPdf").classList.add("hidden");
  document.getElementById("stPrivacy").classList.add("hidden");
  document.getElementById("stOrderCode").classList.add("hidden");
  document.getElementById("btnSupportWa").classList.add("hidden");
  document.getElementById("btnNewPrint").classList.add("hidden");
}

async function simularPagamento() {
  const btn = document.getElementById("btnMockPay");
  const err = document.getElementById("pixErr");
  err.textContent = "";
  btn.disabled = true; btn.textContent = "Confirmando...";
  try {
    // Modo teste: sem o PIN técnico, qualquer pessoa com o link imprimiria de graça
    let testPin = sessionStorage.getItem("totem_admin_pin") || "";
    if (!testPin) testPin = (prompt("Modo teste: digite o PIN técnico") || "").trim();
    const res = await fetch(`/api/jobs/${currentJob.id}/pay-mock`, {
      method: "POST",
      headers: { "X-Admin-Pin": testPin },
    });
    const d = await res.json();
    if (res.status === 401) sessionStorage.removeItem("totem_admin_pin");
    else if (res.ok) sessionStorage.setItem("totem_admin_pin", testPin);
    if (!res.ok) throw new Error(d.detail || "Erro ao confirmar pagamento");
    currentJob = d;
    showApprovedImmediate(d.job_type);
    startPolling();
  } catch (e) {
    err.textContent = e.message;
    btn.disabled = false; btn.textContent = "Simular Pagamento (Modo Teste)";
  }
}

const ICON_OK = `<svg width="54" height="54" viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2.2" style="margin-bottom:10px;"><circle cx="12" cy="12" r="10"/><polyline points="8 12.5 11 15.5 16.5 9.5"/></svg>`;
const ICON_WARN = `<svg width="54" height="54" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2.2" style="margin-bottom:10px;"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`;

function buildWhatsappHelpUrl(rawSupport, shortCode) {
  const val = (rawSupport || "").trim();
  if (!val) return "";
  const machine = publicStatus.machine_name || "PrintFácil";
  const text = encodeURIComponent(`Olá! Preciso de ajuda com o pedido #${shortCode} no ${machine}.`);
  if (/^https?:\/\//i.test(val)) {
    return val + (val.includes("?") ? "&" : "?") + "text=" + text;
  }
  const digits = val.replace(/\D/g, "");
  if (!digits) return "";
  const phone = digits.length <= 11 ? ("55" + digits) : digits;
  return `https://wa.me/${phone}?text=${text}`;
}

function updateOrderSupportUI(job, isTerminal) {
  const codeEl = document.getElementById("stOrderCode");
  const waBtn = document.getElementById("btnSupportWa");
  const shortCode = String((job && job.id) || "").slice(0, 4).toUpperCase();
  if (isTerminal && shortCode) {
    codeEl.textContent = `Código do pedido: #${shortCode}`;
    codeEl.classList.remove("hidden");
    const waUrl = buildWhatsappHelpUrl(publicStatus.support_whatsapp, shortCode);
    if (waUrl) {
      waBtn.href = waUrl;
      waBtn.classList.remove("hidden");
    } else {
      waBtn.classList.add("hidden");
    }
  } else {
    codeEl.classList.add("hidden");
    waBtn.classList.add("hidden");
  }
}

function renderJobStatus(d) {
  showOnly("stepStatus");
  const vis = document.getElementById("stVisual");
  const title = document.getElementById("stTitle");
  const msg = document.getElementById("stMsg");
  const priv = document.getElementById("stPrivacy");
  const btnNew = document.getElementById("btnNewPrint");
  const btnDl = document.getElementById("btnDownloadPdf");

  if (d.status === "PAID" || d.status === "PRINTING") {
    updateOrderSupportUI(d, false);
    const liveMsg = (d.message || "").trim();
    const isWaitAlert = /tampa|gaveta|sem papel|bandeja|recupera/i.test(liveMsg);
    vis.innerHTML = isWaitAlert ? ICON_WARN : '<div class="spinner"></div>';
    if (isWaitAlert) {
      title.textContent = "Atenção na impressora";
      msg.textContent = liveMsg;
    } else {
      title.textContent = d.status === "PAID"
        ? (d.job_type === "SCAN_PDF" ? "Pagamento aprovado — preparando seu PDF..." : "Pagamento aprovado — preparando impressão...")
        : (d.job_type === "SCAN_PDF" ? "Gerando seu PDF..." : "Imprimindo agora...");
      msg.textContent = (d.status === "PRINTING" && liveMsg)
        ? liveMsg
        : (d.job_type === "SCAN_PDF"
          ? "Pagamento confirmado! Preparando o arquivo."
          : "Pagamento aprovado! Retire suas folhas na bandeja assim que sair.");
    }
  } else if (d.status === "COMPLETED") {
    if (pollTimer) clearInterval(pollTimer);
    clearActiveJob();
    vis.innerHTML = ICON_OK;
    if (d.job_type === "SCAN_PDF") {
      title.textContent = "PDF pronto!";
      msg.textContent = "Toque abaixo para baixar. O arquivo se apaga sozinho em 15 minutos.";
      const tok = encodeURIComponent(d.download_token || "");
      btnDl.href = `/api/jobs/${d.id}/download?token=${tok}`;
      btnDl.classList.remove("hidden");
    } else {
      title.textContent = "Impressão concluída!";
      msg.textContent = "Pode retirar suas folhas. Se usou o scanner, lembre-se do seu original!";
      btnDl.classList.add("hidden");
    }
    priv.classList.remove("hidden");
    btnNew.classList.remove("hidden");
    updateOrderSupportUI(d, true);
  } else if (d.status === "REFUNDED") {
    if (pollTimer) clearInterval(pollTimer);
    clearActiveJob();
    vis.innerHTML = ICON_WARN;
    title.textContent = "Pix devolvido";
    msg.textContent = d.message || "Detectamos um problema na impressora e estornamos automaticamente.";
    priv.classList.remove("hidden");
    btnNew.classList.remove("hidden");
    updateOrderSupportUI(d, true);
  } else if (d.status === "RETAINED") {
    updateOrderSupportUI(d, true);
    vis.innerHTML = ICON_WARN;
    title.textContent = "A impressora parou";
    msg.textContent = "Se faltou papel ou a tampa abriu, basta arrumar: suas folhas saem sozinhas. Se não for possível imprimir, devolvemos o valor das que faltarem.";
  } else if (d.status === "REFUNDING") {
    updateOrderSupportUI(d, false);
    vis.innerHTML = '<div class="spinner"></div>';
    title.textContent = "Devolvendo seu Pix...";
    msg.textContent = "Estamos devolvendo o valor das folhas que não saíram.";
  } else if (d.status === "LATE_PAYMENT_REFUND") {
    updateOrderSupportUI(d, false);
    vis.innerHTML = '<div class="spinner"></div>';
    title.textContent = "Devolvendo seu Pix...";
    msg.textContent = "O pagamento chegou depois do prazo. Estamos devolvendo o valor.";
  } else if (d.status === "EXPIRED") {
    if (pollTimer) clearInterval(pollTimer);
    clearActiveJob();
    vis.innerHTML = ICON_WARN;
    title.textContent = "Pix expirado";
    msg.textContent = "O prazo para pagamento encerrou e o arquivo foi apagado por segurança. Se pagou após o prazo, o estorno é automático.";
    priv.classList.remove("hidden");
    btnNew.classList.remove("hidden");
    updateOrderSupportUI(d, true);
  } else if (d.status === "PENDING_AUDIT") {
    if (pollTimer) clearInterval(pollTimer);
    clearActiveJob();
    vis.innerHTML = ICON_WARN;
    title.textContent = "Verificação técnica em andamento";
    msg.textContent = `Não conseguimos confirmar o pedido #${String(d.id || "").slice(0, 4).toUpperCase()}. Se sua folha não saiu, informe este código ao suporte.`;
    priv.classList.remove("hidden");
    btnNew.classList.remove("hidden");
    updateOrderSupportUI(d, true);
  } else if (d.status === "REFUND_ERROR" || d.status === "FAILED") {
    if (pollTimer) clearInterval(pollTimer);
    clearActiveJob();
    vis.innerHTML = ICON_WARN;
    title.textContent = "Estorno enviado ao suporte";
    msg.textContent = `O pedido #${String(d.id || "").slice(0, 4).toUpperCase()} falhou na impressão e já foi sinalizado para devolução.`;
    priv.classList.remove("hidden");
    btnNew.classList.remove("hidden");
    updateOrderSupportUI(d, true);
  }
}

function startPolling() {
  if (pollTimer) clearInterval(pollTimer);
  let inFlight = false;
  const check = async () => {
    if (!currentJob || inFlight) return;
    inFlight = true;
    const ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
    const abortId = ctrl ? setTimeout(() => ctrl.abort(), 8000) : null;
    try {
      const res = await fetch(`/api/jobs/${currentJob.id}`, ctrl ? { signal: ctrl.signal } : undefined);
      if (!res.ok) return;
      const d = await res.json();
      currentJob = d;
      if (d.status === "AWAITING_PAYMENT") return;
      renderJobStatus(d);
    } catch (_) {
      // Oscilação temporária de rede no celular — tenta novamente no próximo ciclo
    } finally {
      if (abortId) clearTimeout(abortId);
      inFlight = false;
    }
  };
  check();
  pollTimer = setInterval(check, 1500);
}

async function restoreActiveJobIfAny() {
  const params = new URLSearchParams(window.location.search);
  const shareErr = params.get("share_err");
  if (shareErr) {
    const errEl = document.getElementById("uploadErr");
    if (errEl) errEl.textContent = "Não foi possível ler o arquivo compartilhado. Selecione manualmente abaixo.";
    clearActiveJob();
    return;
  }

  const jobId = params.get("job") || localStorage.getItem(ACTIVE_JOB_KEY);
  if (!jobId) return;

  try {
    const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`);
    if (!res.ok) {
      clearActiveJob();
      return;
    }
    const d = await res.json();
    currentJob = d;
    if (d.status === "DRAFT") {
      openConfig(d);
    } else if (d.status === "AWAITING_PAYMENT") {
      openPixStep(d);
    } else if (["PAID", "PRINTING", "RETAINED", "REFUNDING", "LATE_PAYMENT_REFUND"].includes(d.status)) {
      renderJobStatus(d);
      startPolling();
    } else if (["COMPLETED", "REFUNDED", "EXPIRED", "PENDING_AUDIT", "REFUND_ERROR", "FAILED"].includes(d.status)) {
      renderJobStatus(d);
    } else {
      clearActiveJob();
    }
  } catch (_) {}
}

function resetFlow() {
  if (pollTimer) clearInterval(pollTimer);
  currentJob = null;
  clearActiveJob();
  for (const id of ["fileDoc", "fileFront", "fileBack"]) document.getElementById(id).value = "";
  for (const id of ["dzDoc", "dzFront", "dzBack"]) document.getElementById(id).classList.remove("has-file");
  const prev = document.getElementById("dzDocPreview");
  const icon = document.getElementById("dzDocIcon");
  if (prev) prev.classList.add("hidden");
  if (icon) icon.classList.remove("hidden");
  document.getElementById("dzDocTitle").textContent = "Toque para escolher o arquivo";
  document.getElementById("dzDocSub").textContent = "PDF, foto da galeria, boleto ou comprovante";
  document.getElementById("dzFrontTitle").textContent = "Foto da FRENTE";
  document.getElementById("dzFrontSub").textContent = "Toque para tirar foto ou abrir galeria";
  document.getElementById("dzBackTitle").textContent = "Foto do VERSO";
  document.getElementById("dzBackSub").textContent = "Montamos os dois lados em 1 folha A4";
  document.getElementById("btnDownloadPdf").classList.add("hidden");
  document.getElementById("stPrivacy").classList.add("hidden");
  document.getElementById("stOrderCode").classList.add("hidden");
  document.getElementById("btnSupportWa").classList.add("hidden");
  document.getElementById("btnNewPrint").classList.add("hidden");
  loadPublicStatus();
}

(async () => {
  initIosInstallHint();
  await loadPublicStatus();
  await restoreActiveJobIfAny();
})();
