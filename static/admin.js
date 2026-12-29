let adminPin = sessionStorage.getItem("totem_admin_pin") || "";
let autoTimer = null;
let currentPeriod = "month";
let lastDash = null;
let lastClientUrl = "";
let lastPartnerUrl = "";

function brl(v) { return "R$ " + Number(v || 0).toFixed(2).replace(".", ","); }

function escHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showToast(msg, isErr = false) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.style.background = isErr ? "#dc2626" : "#10b981";
  t.classList.add("show");
  clearTimeout(t._timer);
  t._timer = setTimeout(() => t.classList.remove("show"), isErr ? 6000 : 2800);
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
  if (!res.ok) {
    const d = await res.json().catch(() => ({}));
    err.textContent = res.status === 429 ? d.detail : "PIN incorreto.";
    return;
  }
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
  document.getElementById("sP1Color").value = s.price_color_first_page || "3.50";
  document.getElementById("sP2Color").value = s.price_color_extra_page || "2.00";
  document.getElementById("sPScan").value = s.price_scan_page || "0.50";
  document.getElementById("sSupportsColor").value = s.printer_supports_color || "0";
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
  document.getElementById("sAllowFlatbed").value = s.allow_flatbed || "0";
  document.getElementById("sReqScanCode").value = s.require_scan_presence_code || "0";
  document.getElementById("sMaintMode").value = (s.maintenance_mode === "1" || s.machine_mode === "MAINTENANCE") ? "1" : "0";
  document.getElementById("sSupportWa").value = s.support_whatsapp || "";
  document.getElementById("sPixExpire").value = s.pix_expire_minutes || "10";
  document.getElementById("sTgStore").value = s.partner_telegram_chat_id || "";
  document.getElementById("sHeartbeat").value = s.heartbeat_url || "";
  document.getElementById("sCommWrite").value = s.snmp_write_community || "";
  document.getElementById("sMaxPages").value = s.max_pages_per_order || "100";
  document.getElementById("sMaxInk").value = s.max_ink_coverage_pct || "75";
  document.getElementById("sTgToken").value = s.telegram_bot_token || "";
  document.getElementById("sTgChat").value = s.telegram_chat_id || "";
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
    price_color_first_page: document.getElementById("sP1Color").value,
    price_color_extra_page: document.getElementById("sP2Color").value,
    price_scan_page: document.getElementById("sPScan").value,
    printer_supports_color: document.getElementById("sSupportsColor").value,
    revenue_share_pct: document.getElementById("sShare").value,
    admin_pin: document.getElementById("sPin").value.trim(),
    partner_pin: document.getElementById("sPartnerPin").value.trim(),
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
    allow_flatbed: document.getElementById("sAllowFlatbed").value,
    require_scan_presence_code: document.getElementById("sReqScanCode").value,
    maintenance_mode: document.getElementById("sMaintMode").value,
    support_whatsapp: document.getElementById("sSupportWa").value.trim(),
    pix_expire_minutes: document.getElementById("sPixExpire").value || "10",
    partner_telegram_chat_id: document.getElementById("sTgStore").value.trim(),
    heartbeat_url: document.getElementById("sHeartbeat").value.trim(),
    snmp_write_community: document.getElementById("sCommWrite").value.trim(),
    max_pages_per_order: document.getElementById("sMaxPages").value || "100",
    max_ink_coverage_pct: document.getElementById("sMaxInk").value || "75",
    telegram_bot_token: document.getElementById("sTgToken").value.trim(),
    telegram_chat_id: document.getElementById("sTgChat").value.trim(),
  };
  const res = await apiAdmin("/api/admin/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const d = await res.json().catch(() => ({}));
    showToast(d.detail || "Não foi possível salvar", true);
    return false;
  }
  if (body.admin_pin) adminPin = body.admin_pin;
  {
    sessionStorage.setItem("totem_admin_pin", adminPin);
    document.getElementById("hdrTitle").textContent = body.machine_name || "Totem Admin";
    showToast("Configurações salvas!");
    refreshAll();
  }
  return true;
}

async function testTelegramAlert() {
  const btn = document.getElementById("btnTestTg");
  btn.disabled = true; btn.textContent = "Enviando...";
  try {
    if (!(await saveSettings())) return;
    const res = await apiAdmin("/api/admin/test-telegram", { method: "POST" });
    const d = await res.json();
    showToast(d.message || "Concluído", !d.ok);
  } catch (e) {
    showToast("Erro: " + e.message, true);
  } finally {
    btn.disabled = false; btn.textContent = "Testar Telegram";
  }
}

async function probePrinterIp() {
  const ip = document.getElementById("sIp").value.trim();
  const comm = document.getElementById("sComm").value.trim() || "public";
  const out = document.getElementById("probeResult");
  const btn = document.getElementById("btnProbePrinter");
  if (!ip) { showToast("Digite o IP da impressora primeiro", true); return; }
  btn.disabled = true; btn.textContent = "Consultando...";
  out.textContent = "";
  try {
    const res = await apiAdmin("/api/admin/probe-printer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ip, community: comm }),
    });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || "Falha ao consultar SNMP");
    if (!d.online) {
      out.style.color = "#f87171";
      out.textContent = `Sem resposta SNMP em ${ip}: ${d.block_reason || "offline"}`;
      showToast("Impressora não respondeu SNMP", true);
      return;
    }
    const supList = Object.entries(d.supplies || {})
      .filter(([, v]) => v !== null)
      .map(([k, v]) => `${k}: ${v}%`)
      .join(" • ");
    const colorTag = d.is_color ? "COLORIDA detectada!" : "Monocromática (P&B)";
    document.getElementById("sSupportsColor").value = d.is_color ? "1" : "0";
    out.style.color = "#34d399";
    out.textContent = `OK! ${d.model || ip} | ${colorTag} | Contador: ${d.life_count ?? "-"} | ${supList || "Sem leitura de suprimentos"}`;
    showToast(d.is_color ? "Impressora COLORIDA detectada! Clique em Salvar Tudo." : "Impressora detectada! Clique em Salvar Tudo.");
  } catch (e) {
    out.style.color = "#f87171";
    out.textContent = "Erro: " + e.message;
  } finally {
    btn.disabled = false; btn.textContent = "Detectar SNMP";
  }
}

async function restartPrinter() {
  if (!confirm("Reiniciar a impressora agora? O que estiver na fila dela será apagado.")) return;
  const res = await apiAdmin("/api/admin/restart-printer", { method: "POST" });
  const d = await res.json();
  showToast(d.message || d.detail || "Concluído", !d.ok);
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

async function downloadQrPoster() {
  const btn = document.getElementById("btnQrPoster");
  if (btn) { btn.disabled = true; btn.textContent = "Gerando PDF A4..."; }
  try {
    const res = await apiAdmin("/api/admin/qr-poster");
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || "Erro ao gerar placa QR");
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "placa_qr_printfacil_a4.pdf";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    showToast("Placa QR (PDF A4) baixada!");
  } catch (e) {
    showToast("Erro: " + e.message, true);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "Baixar Placa QR (PDF A4)"; }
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
  document.getElementById("sMaintMode").value = enable ? "1" : "0";
  showToast(enable ? "Modo manutenção ativado" : "Totem liberado novamente");
  refreshAll();
}

async function retryRefund(jobId) {
  const res = await apiAdmin(`/api/admin/jobs/${jobId}/retry-refund`, { method: "POST" });
  const d = await res.json();
  showToast(d.message || d.detail || "Concluído", !d.ok);
  refreshAll();
}

async function resolveAudit(jobId, action) {
  const question = action === "refund"
    ? "Devolver o valor TOTAL deste pedido? Antes, cancele o trabalho na impressora (ou desligue e ligue), senão as folhas podem sair de graça."
    : "Confirmar que o cliente recebeu as folhas? O pedido será encerrado sem estorno.";
  if (!confirm(question)) return;
  const res = await apiAdmin(`/api/admin/jobs/${jobId}/resolve-audit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action }),
  });
  const d = await res.json();
  showToast(d.message || d.detail || "Concluído", !d.ok);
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
    if (s.pending_audit_count > 0) {
      banners.push(`${s.pending_audit_count} pedido(s) parados ou em auditoria: confira no Histórico`);
    }
    if (d.weak_pins) {
      banners.push("PIN técnico curto ou PIN da loja padrão: troque em Configurações antes de ativar o Pix real");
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
      tb.className = "pill warn"; tb.innerHTML = `<span class="dot"></span>${escHtml(d.tunnel_status)}`;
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
        const pct = Math.max(0, Math.min(100, Number(v) || 0));
        sbox.innerHTML += `
          <div class="supply">
            <div class="supply-head"><span>${escHtml(k)}</span><strong>${pct}%</strong></div>
            <div class="bar-bg"><div class="bar-fill ${pct <= 15 ? "low" : ""}" style="width:${pct}%"></div></div>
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

    const pBox = document.getElementById("presenceBox");
    if (d.require_scan_code && d.presence_code) {
      document.getElementById("presenceCodeVal").textContent = d.presence_code;
      pBox.classList.remove("hidden");
    } else {
      pBox.classList.add("hidden");
    }

    document.getElementById("fPages").textContent = s.billed_pages;
    document.getElementById("fGross").textContent = brl(s.gross_revenue);
    document.getElementById("fShare").textContent = `${brl(s.partner_share)} (${s.revenue_share_pct}%)`;
    document.getElementById("fNet").textContent = brl(s.net_owner);
    document.getElementById("fMaint").textContent = s.maintenance_pages;
    document.getElementById("fDev").textContent = s.deviation_pages;

    const jt = document.getElementById("jobsTable");
    jt.innerHTML = d.report.recent_jobs.map(j => {
      const safeId = escHtml(j.id);
      const retryBtn = (j.status === "REFUND_ERROR")
        ? ` <button class="btn danger-btn mini" onclick="retryRefund('${safeId}')">Reenviar</button>`
        : (j.status === "PENDING_AUDIT" || j.status === "RETAINED")
          ? ` <button class="btn secondary mini" onclick="resolveAudit('${safeId}', 'delivered')">Entregue</button>`
            + ` <button class="btn danger-btn mini" onclick="resolveAudit('${safeId}', 'refund')">Estornar</button>`
          : "";
      const refundInfo = (j.status === "REFUNDED" && j.refund_amount != null)
        ? `<br><small>devolvido ${brl(j.refund_amount)}</small>`
        : "";
      const counterCol = (j.job_type === "SCAN_PDF")
        ? "PDF Digital"
        : `${escHtml(j.count_before ?? "-")} → ${escHtml(j.count_after ?? "-")}`;
      return `
        <tr>
          <td>${escHtml(j.created_at)}</td>
          <td><strong>[${escHtml(j.job_type)}${j.color_mode === "color" ? " • COR" : ""}]</strong> ${escHtml(j.filename)}</td>
          <td>${escHtml(j.total_billable_pages)}${j.duplex ? " (D)" : ""}</td>
          <td>${brl(j.amount)}${refundInfo}</td>
          <td title="${escHtml(j.message || "")}">${escHtml(j.status)}</td>
          <td>${counterCol}${retryBtn}</td>
        </tr>`;
    }).join("") || "<tr><td colspan='6' style='color:var(--muted)'>Nenhum pedido neste período.</td></tr>";

    const dt = document.getElementById("devTable");
    dt.innerHTML = d.report.recent_deviations.map(x => `
      <tr>
        <td>${escHtml(x.detected_at)}</td>
        <td>${escHtml(x.prev_counter)}</td>
        <td>${escHtml(x.new_counter)}</td>
        <td style="color:#f87171;font-weight:700;">+${escHtml(x.delta_pages)}</td>
        <td>${escHtml(x.note)}</td>
      </tr>
    `).join("") || "<tr><td colspan='5' style='color:var(--muted)'>Nenhum desvio neste período.</td></tr>";
  } catch (e) {
    console.error(e);
  }
}

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
  });
}

if (adminPin) showApp();
