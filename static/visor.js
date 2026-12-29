let pin = sessionStorage.getItem("totem_admin_pin") || "";
let timer = null;

async function login() {
  const p = document.getElementById("pinIn").value.trim();
  const res = await fetch("/api/admin/login", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({ pin: p }),
  });
  if (!res.ok) {
    const d = await res.json().catch(() => ({}));
    document.getElementById("loginErr").textContent = res.status === 429 ? d.detail : "PIN incorreto";
    return;
  }
  pin = p;
  sessionStorage.setItem("totem_admin_pin", p);
  init();
}

async function init() {
  const res = await fetch("/api/visor/config", { headers: { "X-Admin-Pin": pin } });
  if (res.status === 401) {
    pin = "";
    document.getElementById("loginBox").classList.remove("hidden");
    document.getElementById("appBox").classList.add("hidden");
    return;
  }
  const c = await res.json();
  document.getElementById("loginBox").classList.add("hidden");
  document.getElementById("appBox").classList.remove("hidden");

  document.getElementById("fEnabled").checked = Boolean(c.enabled);
  document.getElementById("fW").value = c.width;
  document.getElementById("fH").value = c.height;
  document.getElementById("fTop").value = c.pad_top;
  document.getElementById("fBot").value = c.pad_bottom;
  document.getElementById("fQr").value = c.qr_size;
  document.getElementById("fBadge").value = c.badge;
  document.getElementById("fL1").value = c.line1;
  document.getElementById("fL2").value = c.line2;
  document.getElementById("fL3").value = c.line3;
  document.getElementById("fB1").value = c.bullet1;
  document.getElementById("fB2").value = c.bullet2;
  document.getElementById("fB3").value = c.bullet3;
  document.getElementById("fHint").value = c.qr_hint;
  document.getElementById("fFooter").value = c.footer;
  document.getElementById("fPjl").value = c.pjl_text || "";
  refreshPreview();
}

function applyPreset(w, h, top, bot, qr) {
  document.getElementById("fW").value = w;
  document.getElementById("fH").value = h;
  document.getElementById("fTop").value = top;
  document.getElementById("fBot").value = bot;
  document.getElementById("fQr").value = qr;
  saveAndPreview();
}

function debounceSave() {
  clearTimeout(timer);
  timer = setTimeout(saveAndPreview, 300);
}

async function saveAndPreview() {
  clearTimeout(timer);
  const payload = {
    enabled: document.getElementById("fEnabled").checked,
    width: parseInt(document.getElementById("fW").value, 10) || 800,
    height: parseInt(document.getElementById("fH").value, 10) || 360,
    pad_top: parseInt(document.getElementById("fTop").value, 10) || 0,
    pad_bottom: parseInt(document.getElementById("fBot").value, 10) || 0,
    qr_size: parseInt(document.getElementById("fQr").value, 10) || 270,
    badge: document.getElementById("fBadge").value,
    line1: document.getElementById("fL1").value,
    line2: document.getElementById("fL2").value,
    line3: document.getElementById("fL3").value,
    bullet1: document.getElementById("fB1").value,
    bullet2: document.getElementById("fB2").value,
    bullet3: document.getElementById("fB3").value,
    qr_hint: document.getElementById("fHint").value,
    footer: document.getElementById("fFooter").value,
    pjl_text: document.getElementById("fPjl").value,
  };
  const res = await fetch("/api/visor/config", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Admin-Pin": pin },
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    const now = new Date().toLocaleTimeString("pt-BR");
    document.getElementById("statusMsg").textContent =
      `Salvo (${payload.width}x${payload.height}) às ${now} — tela_mx611.jpg/.png atualizados!`;
    document.getElementById("previewTitle").textContent =
      `Preview (${payload.width}×${payload.height})`;
  }
  refreshPreview();
}

// O PIN vai no cabeçalho, nunca na URL (que fica em histórico e logs)
async function fetchVisorImage(query) {
  const res = await fetch(`/api/visor/image?${query}&t=${Date.now()}`, { headers: { "X-Admin-Pin": pin } });
  if (!res.ok) throw new Error("Não foi possível gerar a imagem.");
  return URL.createObjectURL(await res.blob());
}

let previewUrl = "";
async function refreshPreview() {
  const g = document.getElementById("fGuides").checked ? "1" : "0";
  try {
    const url = await fetchVisorImage(`fmt=png&guides=${g}`);
    document.getElementById("previewImg").src = url;
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = url;
  } catch (e) {
    document.getElementById("statusMsg").textContent = e.message;
  }
}

async function downloadImg(fmt) {
  await saveAndPreview();
  try {
    const url = await fetchVisorImage(`fmt=${fmt}&guides=0&download=1`);
    const a = document.createElement("a");
    a.href = url;
    a.download = `tela_visor.${fmt}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  } catch (e) {
    document.getElementById("statusMsg").textContent = e.message;
  }
}

async function pushPjl(enable) {
  await saveAndPreview();
  const res = await fetch("/api/visor/pjl", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Admin-Pin": pin },
    body: JSON.stringify({ enable }),
  });
  const d = await res.json();
  document.getElementById("statusMsg").textContent = d.message || d.detail || "";
}

if (pin) init();
