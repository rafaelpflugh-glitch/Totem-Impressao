let currentJob = null;
let pollTimer = null;
let blockedPollTimer = null;
let recalcTimer = null;
let countdownTimer = null;
let recalcChain = Promise.resolve(true);
let publicStatus = {};
let deferredInstallPrompt = null;
let scanMode = "XEROX";
let uploading = false;
let currentStep = "";
let thumbUrls = [];
let pdfPending = false;
const ACTIVE_JOB_KEY = "totem_active_job_id";
const MAX_FILE_MB = 20;

const $ = (id) => document.getElementById(id);
const show = (id, on = true) => $(id).classList.toggle("hidden", !on);
const text = (id, v) => { $(id).textContent = v; };
const radio = (name) => document.querySelector(`input[name="${name}"]:checked`).value;
const setRadio = (name, v) => { document.querySelector(`input[name="${name}"][value="${v}"]`).checked = true; };
const brl = (v) => "R$ " + Number(v || 0).toFixed(2).replace(".", ",");
const pages = (n) => `${n} ${n === 1 ? "página" : "páginas"}`;

// --- Instalação do app ---
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
  });
}

function canOfferInstall() {
  const installed = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  return !installed && !store.get("totem_pwa_dismissed");
}

window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  deferredInstallPrompt = e;
  if (canOfferInstall()) show("pwaInstallBar");
});
window.addEventListener("appinstalled", () => {
  deferredInstallPrompt = null;
  show("pwaInstallBar", false);
});

function initIosInstallHint() {
  const ua = navigator.userAgent || "";
  if (!canOfferInstall() || !/iPhone|iPad|iPod/i.test(ua) || /CriOS|FxiOS/i.test(ua)) return;
  $("pwaBarText").innerHTML = "<strong>Usa sempre?</strong>Toque em Compartilhar e em Adicionar à Tela de Início.";
  show("btnPwaInstall", false);
  show("pwaInstallBar");
}

async function triggerPwaInstall() {
  if (!deferredInstallPrompt) return;
  deferredInstallPrompt.prompt();
  try { await deferredInstallPrompt.userChoice; } catch (_) {}
  deferredInstallPrompt = null;
  show("pwaInstallBar", false);
}

function dismissPwaBar() {
  store.set("totem_pwa_dismissed", "1");
  show("pwaInstallBar", false);
}

// --- Pedido em andamento: sobrevive a fechar a aba ou ir ao app do banco ---
function setJobInUrl(jobId) {
  const u = new URL(location.href);
  for (const k of ["job", "shared", "share_err"]) u.searchParams.delete(k);
  if (jobId) u.searchParams.set("job", jobId);
  history.replaceState({}, "", u);
}
function persistActiveJob(jobId) { store.set(ACTIVE_JOB_KEY, jobId); setJobInUrl(jobId); }
function clearActiveJob() { store.del(ACTIVE_JOB_KEY); setJobInUrl(null); }
function stopPolling() { clearInterval(pollTimer); pollTimer = null; }

// --- Navegação entre telas ---
const STEPS = { loadingCard: 0, blockedCard: 0, stepUpload: 0, stepScanMore: 1, stepConfig: 1, stepPix: 2, stepStatus: 3 };

function showOnly(id) {
  if (id === currentStep) return;
  currentStep = id;
  for (const el of Object.keys(STEPS)) show(el, el === id);
  const num = STEPS[id];
  show("stepper", num > 0);
  for (let i = 1; i <= 3; i++) {
    $("st" + i).className = i < num ? "done" : i === num ? "active" : "";
    $("st" + i).toggleAttribute("aria-current", i === num);
  }
  if (id !== "blockedCard") { clearInterval(blockedPollTimer); blockedPollTimer = null; }
  if (id !== "stepPix") clearInterval(countdownTimer);
  focusTitle($(id));
}

// Leva o leitor de tela e a rolagem para o começo da tela nova
function focusTitle(box) {
  const h = box.querySelector("h2[tabindex]");
  if (h && h.offsetParent) h.focus({ preventScroll: true });
  window.scrollTo(0, 0);
}

function showError(id, msg) {
  text(id, msg);
  if (msg) $(id).scrollIntoView({ block: "nearest" });
}

// --- Situação do totem ---
async function loadPublicStatus() {
  let d;
  try {
    const res = await fetch("/api/public/status");
    if (!res.ok) throw new Error();
    d = await res.json();
  } catch (_) {
    if (!currentJob) showBlocked("Sem conexão com o totem", "Confira o Wi-Fi ou os dados móveis do seu celular.");
    return;
  }
  publicStatus = d;
  text("machineName", d.machine_name);
  text("priceDoc", `A partir de ${brl(d.price_first_page)}`);
  text("priceId", brl(d.price_first_page));
  text("priceCopy", brl(d.price_first_page));
  text("priceScan", brl(d.price_scan_page));
  if (currentJob) return;
  if (d.available) {
    if (currentStep !== "stepUpload") setTab("home");
    showOnly("stepUpload");
  } else if (d.maintenance_mode) {
    showBlocked("Totem em manutenção", d.reason);
  } else {
    showBlocked(/outra impress|outro cliente/i.test(d.reason) ? "Só um instante" : "Totem indisponível agora", d.reason);
  }
}

function showBlocked(title, reason) {
  text("blockedTitle", title);
  text("blockedReason", reason);
  showOnly("blockedCard");
  if (!blockedPollTimer) blockedPollTimer = setInterval(loadPublicStatus, 5000);
}

function setTab(t) {
  const isScan = t === "XEROX" || t === "SCAN_PDF";
  if (isScan) scanMode = t;
  show("panelHome", t === "home");
  show("panelId", t === "id");
  show("panelScan", isScan);
  for (const id of ["homeErr", "idErr", "scanErr"]) text(id, "");
  if (isScan) updateScanUI();
  if (currentStep === "stepUpload") focusTitle($("stepUpload"));
}

// --- Envio de arquivos ---
function postFiles(url, files, onProgress) {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    for (const [k, f] of Object.entries(files)) fd.append(k, f);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    xhr.onerror = () => reject(new Error("A conexão caiu durante o envio. Tente de novo."));
    xhr.onload = () => {
      let d = {};
      try { d = JSON.parse(xhr.responseText); } catch (_) {}
      if (xhr.status >= 200 && xhr.status < 300 && d.id) resolve(d);
      else reject(new Error(typeof d.detail === "string" ? d.detail : "Não foi possível enviar o arquivo."));
    };
    xhr.send(fd);
  });
}

function fileProblem(f) {
  if (/\.(docx?|xlsx?|pptx?|odt)$/i.test(f.name || "")) return "Este tipo não imprime direto. No Word ou Docs, salve como PDF e envie de novo.";
  if (f.size > MAX_FILE_MB * 1024 * 1024) return `O arquivo passa de ${MAX_FILE_MB} MB. Envie uma versão menor.`;
  return "";
}

// Fotos aparecem grandes, para a pessoa ver se escolheu a certa antes de pagar
function setPreview(...files) {
  thumbUrls.forEach((u) => URL.revokeObjectURL(u));
  const drawable = files.length > 0 && files.every((f) => /^image\/(jpe?g|png|webp)$/i.test(f.type));
  thumbUrls = drawable ? files.map((f) => URL.createObjectURL(f)) : [];
  $("cfgPreview").replaceChildren(...thumbUrls.map((u) => Object.assign(new Image(), { src: u, alt: "" })));
  show("cfgPreview", drawable);
  show("cfgThumb", !drawable);
}

// Escolheu, enviou: sem botão intermediário
async function uploadDoc(input) {
  const f = input.files[0];
  if (!f || uploading) return;
  text("homeErr", "");
  const problem = fileProblem(f);
  if (problem) { input.value = ""; showError("homeErr", problem); return; }

  uploading = true;
  $("tileDoc").classList.add("busy");
  text("tileDocTitle", "Enviando…");
  text("tileDocSub", f.name);
  try {
    const d = await postFiles("/api/jobs/upload", { file: f }, (p) => {
      $("uploadBar").style.width = `${Math.round(p * 100)}%`;
      if (p >= 1) text("tileDocTitle", "Preparando…");
    });
    setPreview(f);
    openConfig(d);
  } catch (e) {
    showError("homeErr", e.message);
  } finally {
    uploading = false;
    input.value = "";
    resetDocTile();
  }
}

function resetDocTile() {
  $("tileDoc").classList.remove("busy");
  $("uploadBar").style.width = "0";
  text("tileDocTitle", "Imprimir arquivo");
  text("tileDocSub", "Boleto, currículo, comprovante, foto");
}

function onIdPick(inputId, slotId) {
  const f = $(inputId).files[0];
  const slot = $(slotId);
  text("idErr", "");
  slot.classList.toggle("has-file", Boolean(f));
  if (slot.dataset.url) URL.revokeObjectURL(slot.dataset.url);
  slot.dataset.url = f ? URL.createObjectURL(f) : "";
  slot.style.backgroundImage = f ? `url("${slot.dataset.url}")` : "";
}

async function uploadId() {
  const front = $("fileFront").files[0];
  const back = $("fileBack").files[0];
  text("idErr", "");
  if (!front || !back) {
    showError("idErr", !front && !back ? "Adicione a foto da frente e a do verso." : `Falta a foto ${front ? "do verso" : "da frente"}.`);
    return;
  }
  const problem = fileProblem(front) || fileProblem(back);
  if (problem) { showError("idErr", problem); return; }
  await withBusy("btnUploadId", "Enviando…", "idErr", async () => {
    const d = await postFiles("/api/jobs/upload-id", { front, back }, (p) => {
      text("btnUploadId", p >= 1 ? "Montando a folha…" : `Enviando ${Math.round(p * 100)}%`);
    });
    setPreview(front, back);
    openConfig(d);
  });
}

async function withBusy(btnId, label, errId, fn) {
  const btn = $(btnId);
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = label;
  text(errId, "");
  try {
    await fn();
  } catch (e) {
    showError(errId, e instanceof TypeError ? "Sem conexão. Tente de novo." : e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

async function postJson(url, body, headers = {}) {
  const res = await fetch(url, {
    method: "POST",
    headers: Object.assign(body ? { "Content-Type": "application/json" } : {}, headers),
    body: body ? JSON.stringify(body) : undefined,
  });
  const d = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(typeof d.detail === "string" ? d.detail : "Algo deu errado. Tente de novo.");
    err.status = res.status;
    throw err;
  }
  return d;
}

// --- Cópia e digitalização ---
function scanSource() { return publicStatus.allow_flatbed ? radio("scanSource") : "Feeder"; }

function updateScanUI() {
  const feeder = scanSource() === "Feeder";
  text("scanTitle", scanMode === "SCAN_PDF" ? "Digitalizar para o celular" : "Tirar cópia");
  show("scanSourceWrap", Boolean(publicStatus.allow_flatbed));
  show("scanColorWrap", scanMode === "SCAN_PDF" || Boolean(publicStatus.supports_color));
  show("scanDuplexWrap", feeder);
  show("scanPresenceWrap", Boolean(publicStatus.require_scan_code));
  text("scanTip", feeder
    ? "Coloque as folhas na entrada de cima da máquina, com o texto para cima, sem grampos."
    : "Levante a tampa, coloque a folha no vidro com o texto para baixo e feche.");
}

async function runScan(append) {
  const source = append ? "Platen" : scanSource();
  const allowColor = scanMode === "SCAN_PDF" || Boolean(publicStatus.supports_color);
  const presence_code = $("scanPresenceCode").value.trim();
  const errId = append ? "scanMoreErr" : "scanErr";
  if (!append && publicStatus.require_scan_code && presence_code.length !== 4) {
    showError(errId, "Digite o código de 4 dígitos que aparece na tela da máquina.");
    return;
  }
  await withBusy(append ? "btnScanAdd" : "btnStartScan", "Lendo a folha…", errId, async () => {
    const d = await postJson("/api/jobs/scan", {
      mode: scanMode, source, presence_code,
      color: allowColor ? radio("scanColor") : "Grayscale8",
      adf_duplex: source === "Feeder" && $("scanAdfDuplex").checked,
      job_id: append && currentJob ? currentJob.id : null,
    });
    setPreview();
    currentJob = d;
    persistActiveJob(d.id);
    if (source === "Platen") {
      text("scanMoreInfo", `${pages(d.orig_pages)} ${d.orig_pages === 1 ? "lida" : "lidas"} · ${brl(d.amount)}`);
      showOnly("stepScanMore");
    } else {
      openConfig(d);
    }
  });
}

function finishScanToConfig() { if (currentJob) openConfig(currentJob); }

// --- Conferir o pedido ---
function openConfig(job) {
  currentJob = job;
  persistActiveJob(job.id);
  const scanOnly = job.job_type === "SCAN_PDF";
  const color = !scanOnly && Boolean(publicStatus.supports_color);
  text("cfgFilename", job.filename);
  // Avisa antes de pagar: quem manda foto colorida espera cor
  text("cfgOrigInfo", pages(job.orig_pages) + (scanOnly || color ? "" : " · sai em preto e branco"));
  $("cfgRange").value = job.page_range || "";
  setRadio("cfgPages", job.page_range ? "some" : "all");
  show("rangeInputWrap", Boolean(job.page_range));
  $("cfgCopies").value = job.copies || 1;
  text("cfgCopiesDisp", job.copies || 1);
  $("cfgDuplex").checked = Boolean(job.duplex);
  text("cfgErr", "");

  text("cfgLowResWarn", job.low_res_warning || "");
  show("cfgLowResWarn", Boolean(job.low_res_warning));
  show("colorModeWrap", color);
  if (color) {
    text("lblPriceBw", `a partir de ${brl(publicStatus.price_first_page)}`);
    text("lblPriceColor", `a partir de ${brl(publicStatus.price_color_first_page)}`);
  }
  setRadio("cfgColor", color ? job.color_mode || "color" : "bw");
  show("cfgPrintOptions", !scanOnly);
  show("rangeWrap", job.orig_pages > 1);
  show("duplexWrap", job.orig_pages > 1);
  updateQuoteUI(job);
  showOnly("stepConfig");
}

function onPagesChoice() {
  const some = radio("cfgPages") === "some";
  show("rangeInputWrap", some);
  if (some) $("cfgRange").focus();
  else if ($("cfgRange").value) { $("cfgRange").value = ""; recalcQuote(); }
}

function stepCopies(delta) {
  const next = Math.max(1, Math.min(50, (parseInt($("cfgCopies").value, 10) || 1) + delta));
  $("cfgCopies").value = next;
  text("cfgCopiesDisp", next);
  debouncedRecalc();
}

function debouncedRecalc() {
  clearTimeout(recalcTimer);
  recalcTimer = setTimeout(recalcQuote, 300);
}

function updateQuoteUI(job) {
  currentJob = job;
  const copies = job.job_type !== "SCAN_PDF" && job.copies > 1 ? ` × ${job.copies} cópias` : "";
  text("cfgPagesInfo", pages(copies ? job.selected_pages : job.total_billable_pages) + copies);
  text("cfgAmount", brl(job.amount));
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
  text("cfgErr", "");
  try {
    updateQuoteUI(await postJson(`/api/jobs/${currentJob.id}/configure`, {
      page_range: $("cfgRange").value.trim(),
      copies: parseInt($("cfgCopies").value, 10) || 1,
      duplex: $("cfgDuplex").checked,
      color_mode: radio("cfgColor"),
    }));
    return true;
  } catch (e) {
    showError("cfgErr", e instanceof TypeError ? "Sem conexão. Tente de novo." : e.message);
    return false;
  }
}

// --- Pagamento ---
async function gerarPix() {
  if (!currentJob) return;
  if (radio("cfgPages") === "some" && !$("cfgRange").value.trim()) {
    showError("cfgErr", "Escreva quais páginas quer imprimir ou escolha “Todas”.");
    return;
  }
  await withBusy("btnPix", "Gerando o Pix…", "cfgErr", async () => {
    // Garante que páginas, cópias e cor da tela são as que serão cobradas
    if (!(await recalcQuote())) throw new Error($("cfgErr").textContent);
    openPixStep(await postJson(`/api/jobs/${currentJob.id}/pix`));
  });
}

function openPixStep(d) {
  currentJob = d;
  persistActiveJob(d.id);
  text("pixAmount", brl(d.amount));
  text("pixCode", d.pix_code || "");
  text("pixErr", "");
  $("pixQrSvg").innerHTML = d.pix_qr_svg || "";
  $("pixQrBox").open = window.innerWidth >= 700; // no computador, ler o QR é mais fácil que colar
  const isMock = (d.pix_mode || "").toUpperCase() === "MOCK";
  show("btnMockPay", isMock);
  $("pixWaitText").className = `note ${isMock ? "warn" : "plain"}`;
  text("pixWaitText", isMock ? "Modo teste: nenhum dinheiro é cobrado." : "Assim que o banco confirmar, começa sozinho.");
  showOnly("stepPix");
  startCountdown(Number(d.pix_expires_in));
  startPolling();
}

function startCountdown(seconds) {
  clearInterval(countdownTimer);
  const end = Date.now() + seconds * 1000;
  const tick = () => {
    const left = Math.max(0, Math.round((end - Date.now()) / 1000));
    text("pixCountdown", left ? `Vale por ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "Conferindo com o banco…");
  };
  if (!(seconds >= 0)) { text("pixCountdown", ""); return; }
  tick();
  countdownTimer = setInterval(tick, 1000);
}

function fallbackCopyText(txt) {
  const ta = document.createElement("textarea");
  ta.value = txt;
  ta.readOnly = true;
  ta.style.cssText = "position:fixed;top:-9999px";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (_) {}
  ta.remove();
  return ok;
}

async function copyPix() {
  const txt = $("pixCode").textContent.trim();
  if (!txt) return;
  let copied = false;
  try { await navigator.clipboard.writeText(txt); copied = true; } catch (_) { copied = fallbackCopyText(txt); }
  if (copied) {
    text("btnCopyPix", "Copiado ✓ Agora abra o app do banco");
    setTimeout(() => text("btnCopyPix", "Copiar código Pix"), 6000);
  } else {
    $("pixQrBox").open = true;
    showError("pixErr", "O celular não deixou copiar. Segure o dedo sobre o código abaixo e copie.");
  }
}

function cancelPix() {
  if (confirm("Cancelar o pedido? Se você já pagou, não cancele: espere a confirmação nesta tela.")) resetFlow();
}

async function simularPagamento() {
  const btn = $("btnMockPay");
  btn.disabled = true;
  text("pixErr", "");
  try {
    // Modo teste: sem o PIN técnico, qualquer pessoa com o link imprimiria de graça
    const pin = sessionStorage.getItem("totem_admin_pin") || (prompt("Modo teste: digite o PIN técnico") || "").trim();
    const d = await postJson(`/api/jobs/${currentJob.id}/pay-mock`, null, { "X-Admin-Pin": pin });
    sessionStorage.setItem("totem_admin_pin", pin);
    currentJob = d;
    renderJobStatus(Object.assign({}, d, { status: "PAID" }));
    startPolling();
  } catch (e) {
    if (e.status === 401) sessionStorage.removeItem("totem_admin_pin");
    showError("pixErr", e.message);
  } finally {
    btn.disabled = false;
  }
}

// --- Acompanhamento ---
const VISUALS = {
  work: '<div class="printer" aria-hidden="true"><b></b><u></u></div>',
  ok: '<svg class="i big t-ok" aria-hidden="true"><use href="#i-ok"/></svg>',
  warn: '<svg class="i big t-warn" aria-hidden="true"><use href="#i-warn"/></svg>',
};

// done = acabou: para de consultar e libera outro pedido
function describeStatus(d) {
  const scan = d.job_type === "SCAN_PDF";
  const live = (d.message || "").trim();
  switch (d.status) {
    case "PAID":
      return { icon: "work", title: "Pagamento confirmado", msg: scan ? "Preparando o seu PDF." : "Já vai começar a imprimir." };
    case "PRINTING":
      if (/tampa|gaveta|sem papel|bandeja|recupera/i.test(live)) return { icon: "warn", title: "Atenção na impressora", msg: live };
      return scan
        ? { icon: "work", title: "Gerando o seu PDF", msg: "Só um instante." }
        : { icon: "work", title: "Imprimindo", msg: live || "Aguarde ao lado da máquina." };
    case "COMPLETED":
      return scan
        ? { icon: "ok", done: true, download: true, title: "PDF pronto!", msg: "Baixe agora. O arquivo se apaga em 15 minutos." }
        : { icon: "ok", done: true, title: "Impressão concluída!", msg: "Retire suas folhas. Se usou o scanner, pegue também o original." };
    case "REFUNDED":
      return { icon: "warn", done: true, title: "Pix devolvido", msg: live || "Houve um problema na impressora e devolvemos o seu dinheiro." };
    case "RETAINED":
      return { icon: "warn", help: true, title: "A impressora parou", msg: "Se faltou papel ou a tampa abriu, é só arrumar: suas folhas saem sozinhas. Se não der para imprimir, devolvemos o valor das que faltarem." };
    case "REFUNDING":
      return { icon: "work", title: "Devolvendo o seu Pix", msg: "Estamos devolvendo o valor das folhas que não saíram." };
    case "LATE_PAYMENT_REFUND":
      return { icon: "work", title: "Devolvendo o seu Pix", msg: "O pagamento chegou depois do prazo. Estamos devolvendo o valor." };
    case "EXPIRED":
      return { icon: "warn", done: true, title: "O prazo do Pix acabou", msg: "Se você pagou, o dinheiro volta sozinho. O arquivo foi apagado." };
    case "PENDING_AUDIT":
      return { icon: "warn", done: true, title: "Estamos conferindo", msg: "Não conseguimos confirmar se tudo saiu. Se faltou folha, informe o código abaixo." };
    case "REFUND_ERROR":
    case "FAILED":
      return { icon: "warn", done: true, title: "Vamos devolver o seu Pix", msg: "A impressão falhou e a devolução está na fila do banco. Não precisa fazer nada." };
    default:
      return null;
  }
}

function renderJobStatus(d) {
  const v = describeStatus(d);
  if (!v) return false;
  const changed = $("stTitle").textContent !== v.title || currentStep !== "stepStatus";
  showOnly("stepStatus");
  if (changed) {
    $("stVisual").innerHTML = VISUALS[v.icon];
    text("stTitle", v.title);
    if (v.done && navigator.vibrate && navigator.userActivation?.hasBeenActive) navigator.vibrate(v.icon === "ok" ? 200 : [150, 100, 150]);
  }
  if ($("stMsg").textContent !== v.msg) text("stMsg", v.msg);

  const code = String(d.id || "").slice(0, 4).toUpperCase();
  const help = v.done || v.help;
  const wa = help ? buildWhatsappHelpUrl(publicStatus.support_whatsapp, code) : "";
  text("stSummary", `${pages(d.total_billable_pages)} · ${brl(d.amount)}`);
  show("stSummary", d.status === "COMPLETED");
  text("stOrderCode", `Código do pedido: ${code}`);
  show("stOrderCode", Boolean(help));
  show("btnSupportWa", Boolean(wa));
  if (wa) $("btnSupportWa").href = wa;
  show("btnDownloadPdf", Boolean(v.download));
  $("btnDownloadPdf").onclick = () => { pdfPending = false; };
  if (v.download) $("btnDownloadPdf").href = `/api/jobs/${d.id}/download?token=${encodeURIComponent(d.download_token || "")}`;
  show("btnNewPrint", Boolean(v.done));
  show("btnFinish", Boolean(v.done));
  $("btnFinish").classList.toggle("secondary", Boolean(v.download)); // o destaque é do "Baixar PDF"
  pdfPending = Boolean(v.download);
  if (v.done) { stopPolling(); clearActiveJob(); }
  return true;
}

// O navegador só fecha a página sozinho em alguns casos (app instalado); nos outros fica a despedida
function finishApp() {
  if (pdfPending && !confirm("Já baixou o PDF? Depois de encerrar, ele não abre mais por aqui.")) return;
  stopPolling();
  currentJob = null;
  pdfPending = false;
  clearActiveJob();
  setPreview();
  try { sessionStorage.removeItem("totem_admin_pin"); } catch (_) {}
  $("stVisual").innerHTML = VISUALS.ok;
  text("stTitle", "Obrigado!");
  text("stMsg", "Já pode fechar esta página.");
  for (const id of ["stSummary", "btnDownloadPdf", "btnSupportWa", "btnFinish"]) show(id, false);
  show("stepper", false);
  focusTitle($("stepStatus"));
  window.close();
}

function buildWhatsappHelpUrl(rawSupport, code) {
  const val = (rawSupport || "").trim();
  if (!val) return "";
  const msg = encodeURIComponent(`Olá! Preciso de ajuda com o pedido ${code} no ${publicStatus.machine_name || "PrintFácil"}.`);
  if (/^https?:\/\//i.test(val)) return val + (val.includes("?") ? "&" : "?") + "text=" + msg;
  const digits = val.replace(/\D/g, "");
  return digits ? `https://wa.me/${digits.length <= 11 ? "55" + digits : digits}?text=${msg}` : "";
}

function startPolling() {
  stopPolling();
  let inFlight = false;
  const check = async () => {
    if (!currentJob || inFlight) return;
    inFlight = true;
    const id = currentJob.id;
    const ctrl = new AbortController();
    const abortId = setTimeout(() => ctrl.abort(), 8000);
    try {
      const res = await fetch(`/api/jobs/${id}`, { signal: ctrl.signal });
      if (!res.ok) return;
      const d = await res.json();
      if (!currentJob || currentJob.id !== id) return; // cancelou enquanto a resposta vinha
      currentJob = d;
      if (d.status !== "AWAITING_PAYMENT") renderJobStatus(d);
    } catch (_) {
      // Oscilação de rede no celular: tenta no próximo ciclo
    } finally {
      clearTimeout(abortId);
      inFlight = false;
    }
  };
  pollTimer = setInterval(check, 1500);
  check();
}
// Voltou do app do banco: confere na hora, sem esperar o próximo ciclo
document.addEventListener("visibilitychange", () => { if (!document.hidden && pollTimer) startPolling(); });

async function restoreActiveJobIfAny() {
  const params = new URLSearchParams(location.search);
  if (params.get("share_err")) {
    clearActiveJob();
    showError("homeErr", "Não conseguimos ler o arquivo compartilhado. Escolha o arquivo aqui.");
    return;
  }
  const jobId = params.get("job") || store.get(ACTIVE_JOB_KEY);
  if (!jobId) return;
  try {
    const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`);
    if (!res.ok) { clearActiveJob(); return; }
    const d = await res.json();
    currentJob = d;
    if (d.status === "DRAFT") openConfig(d);
    else if (d.status === "AWAITING_PAYMENT") openPixStep(d);
    else {
      startPolling();
      if (!renderJobStatus(d)) resetFlow();
    }
  } catch (_) {}
}

function resetFlow() {
  stopPolling();
  currentJob = null;
  clearActiveJob();
  setPreview();
  for (const [input, slot] of [["fileFront", "dzFront"], ["fileBack", "dzBack"]]) {
    $(input).value = "";
    onIdPick(input, slot);
  }
  text("stTitle", "");
  currentStep = "";
  loadPublicStatus();
}

(async () => {
  initIosInstallHint();
  await loadPublicStatus();
  await restoreActiveJobIfAny();
})();
