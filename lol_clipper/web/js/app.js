// Roteador, navegação e o painel de tarefas (canto inferior direito).

import { api, tasks } from "./api.js";
import { $, esc, h, icon, toast } from "./ui.js";
import gravacoes from "./views/gravacoes.js";
import estudio from "./views/estudio.js";
import exportados from "./views/exportados.js";
import config from "./views/config.js";

const NAV = [
  { href: "#/", name: "Gravações", match: /^\/?$/ },
  { href: "#/exportados", name: "Exportados", match: /^\/exportados/ },
  { href: "#/ajustes", name: "Ajustes", match: /^\/ajustes/ },
];

const ROUTES = [
  [/^\/?$/, gravacoes],
  [/^\/estudio\/([0-9a-f]{12})$/, estudio],
  [/^\/exportados$/, exportados],
  [/^\/ajustes$/, config],
];

function renderNav() {
  $("#nav").innerHTML = NAV.map((n) => `<a href="${n.href}">${n.name}</a>`).join("");
}

function markNav(path) {
  for (const a of document.querySelectorAll("#nav a")) {
    const item = NAV.find((n) => n.href === a.getAttribute("href"));
    a.classList.toggle("active", item.match.test(path));
  }
}

// Cada tela recebe { view, params, setTitle } e pode devolver uma função de limpeza.
let cleanup = null;
async function route() {
  const path = location.hash.replace(/^#/, "") || "/";
  const found = ROUTES.find(([re]) => re.test(path));
  if (!found) { location.hash = "#/"; return; }
  const [re, screen] = found;
  const params = path.match(re).slice(1).map(decodeURIComponent);
  if (typeof cleanup === "function") cleanup();
  cleanup = null;
  for (const v of document.querySelectorAll("#modal-root video")) v.pause();
  $("#modal-root").innerHTML = "";
  markNav(path);
  setTitle("");
  const view = $("#view");
  view.innerHTML = "";
  view.className = "";
  window.scrollTo(0, 0);
  try {
    cleanup = await screen({ view, params, setTitle });
  } catch (e) {
    view.innerHTML = `<div class="page"><div class="empty">${icon("alert")}<h3>Algo deu errado</h3><p>${esc(e.message)}</p></div></div>`;
  }
}

function setTitle(title, sub = "") {
  $("#top-title").innerHTML = title ? `<b>${esc(title)}</b>${sub ? `<span>${esc(sub)}</span>` : ""}` : "";
  document.title = title ? `${title} · lol-clipper` : "lol-clipper";
}

// --- painel de tarefas ---

const dismissed = new Set(JSON.parse(sessionStorage.getItem("dismissed") || "[]"));
const expanded = new Set();
const seenDone = new Set();
let primed = false;

function renderDock(list) {
  const dock = $("#dock");
  const show = list.filter((t) => !dismissed.has(t.id) && (t.status === "fila" || t.status === "rodando" ||
    (t.terminado && Date.now() / 1000 - t.terminado < 30)));
  dock.innerHTML = "";
  for (const t of show) {
    const pct = Math.round((t.progresso || 0) * 100);
    const head = t.status === "ok" ? icon("check") : t.status === "erro" ? icon("alert") : '<span class="spin"></span>';
    const indeterminate = t.status === "rodando" && pct === 0;
    const el = h(`
      <div class="job ${t.status}">
        <div class="job-head">${head}<b>${esc(t.titulo)}</b>
          ${t.status === "rodando" || t.status === "fila" ? `<span class="muted">${t.status === "fila" ? "na fila" : pct + "%"}</span>` : ""}
          <button class="btn small icon ghost" data-a="close" title="Esconder">${icon("x")}</button>
        </div>
        ${t.status === "ok" || t.status === "erro" ? "" : `<div class="progress${indeterminate ? " indeterminate" : ""}"><i style="width:${pct}%"></i></div>`}
        <div class="job-step">${esc(t.etapa)}</div>
        ${expanded.has(t.id) ? `<pre class="job-log">${esc(t.log.join("\n"))}</pre>` : ""}
        <div class="job-actions">
          <button class="btn small ghost" data-a="log">${expanded.has(t.id) ? "Esconder detalhes" : "Detalhes"}</button>
          ${t.status === "ok" && t.tipo === "exportar" ? `<a class="btn small" href="#/exportados">Ver exportados</a>` : ""}
        </div>
      </div>`);
    el.addEventListener("click", (e) => {
      const a = e.target.closest("[data-a]")?.dataset.a;
      if (a === "close") { dismissed.add(t.id); sessionStorage.setItem("dismissed", JSON.stringify([...dismissed])); renderDock(tasks.list); }
      if (a === "log") { expanded.has(t.id) ? expanded.delete(t.id) : expanded.add(t.id); renderDock(tasks.list); }
    });
    dock.append(el);
    const log = $(".job-log", el);
    if (log) log.scrollTop = log.scrollHeight;
  }
  if (!tasks.loaded) return;
  for (const t of list) {
    if ((t.status === "ok" || t.status === "erro") && !seenDone.has(t.id)) {
      if (primed && t.tipo !== "preparar") {
        toast(t.status === "ok" ? `${t.titulo}: pronto` : `${t.titulo}: ${t.etapa}`, t.status === "ok" ? "ok" : "erro");
      }
      if (primed) window.dispatchEvent(new CustomEvent("lol:changed", { detail: t }));
      seenDone.add(t.id);
    }
  }
  primed = true;
}

async function refreshTop() {
  try {
    const r = await api("/api/resumo");
    $("#top-right").innerHTML = `<span><span class="dot ${r.chave ? "ok" : "bad"}"></span>${r.chave ? "API da Riot" : '<a href="#/ajustes">Falta a chave da Riot</a>'}</span>`;
  } catch { /* painel ainda subindo */ }
}

renderNav();
tasks.on(renderDock);
window.addEventListener("hashchange", route);
route();
refreshTop();
setInterval(refreshTop, 30000);
