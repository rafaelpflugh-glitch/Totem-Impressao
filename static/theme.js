// Carregado no <head>, antes do CSS: a página já nasce no tema e no tamanho de letra escolhidos.
const THEME_KEY = "printfacil_theme";
const BIG_KEY = "printfacil_big";
const store = {
  get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (_) {} },
  del(k) { try { localStorage.removeItem(k); } catch (_) {} },
};

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = theme === "dark" ? "#0C1311" : "#F1F5F3";
}

function toggleTheme() {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  store.set(THEME_KEY, next);
  applyTheme(next);
}

function applyBigText(on) {
  document.documentElement.toggleAttribute("data-big", on);
  document.querySelectorAll("#btnBigText").forEach((b) => b.setAttribute("aria-pressed", String(on)));
}

function toggleBigText() {
  const on = !document.documentElement.hasAttribute("data-big");
  store.set(BIG_KEY, on ? "1" : "0");
  applyBigText(on);
}

applyTheme(store.get(THEME_KEY) || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
applyBigText(store.get(BIG_KEY) === "1");
document.addEventListener("DOMContentLoaded", () => applyBigText(store.get(BIG_KEY) === "1"));

// "2026-12-29 11:11:10" -> "29/12/2026 11:11"
function dateBr(s) {
  const m = /^(\d{4})-(\d\d)-(\d\d)[ T](\d\d:\d\d)/.exec(s || "");
  return m ? `${m[3]}/${m[2]}/${m[1]} ${m[4]}` : String(s ?? "");
}
