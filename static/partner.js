let partnerPin = sessionStorage.getItem("totem_partner_pin") || "";
let currentPeriod = "month";
let timer = null;

function brl(v) { return "R$ " + Number(v || 0).toFixed(2).replace(".", ","); }
function escP(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

async function doLogin() {
  const pin = document.getElementById("pinInput").value.trim();
  const err = document.getElementById("loginErr");
  err.textContent = "";
  const res = await fetch("/api/partner/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pin }),
  });
  if (!res.ok) {
    const d = await res.json().catch(() => ({}));
    err.textContent = res.status === 429 ? d.detail : "PIN incorreto.";
    return;
  }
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

function initPartnerMonth() {
  const el = document.getElementById("partnerMonth");
  if (el && !el.value) {
    const now = new Date();
    const ym = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
    el.value = ym;
  }
}

async function exportPartnerCSV() {
  initPartnerMonth();
  const ym = (document.getElementById("partnerMonth")?.value || "").trim();
  const btn = document.getElementById("btnPartnerCsv");
  if (btn) { btn.disabled = true; btn.textContent = "Gerando CSV..."; }
  try {
    const res = await fetch(`/api/partner/export-csv?month=${encodeURIComponent(ym)}`, {
      headers: { "X-Partner-Pin": partnerPin },
    });
    if (res.status === 401) { logout(); return; }
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      alert(d.detail || "Não foi possível gerar o extrato.");
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `extrato_parceiro_${ym || "mes"}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  } catch (e) {
    alert("Erro de rede ao baixar extrato.");
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "Baixar Extrato (CSV)"; }
  }
}

async function showApp() {
  document.getElementById("loginBox").classList.add("hidden");
  document.getElementById("appBox").classList.remove("hidden");
  initPartnerMonth();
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
        <td>${escP(j.created_at)}</td>
        <td>${escP(j.service)}</td>
        <td>${escP(j.pages)}</td>
        <td>${brl(j.amount)}</td>
        <td><span class="tag ${j.is_ok ? "ok" : "warn"}">${escP(j.status)}</span></td>
      </tr>
    `).join("") || "<tr><td colspan='5' style='color:var(--muted)'>Nenhum atendimento neste período.</td></tr>";
  } catch (e) {
    console.error(e);
  }
}

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
  });
}

if (partnerPin) showApp();
