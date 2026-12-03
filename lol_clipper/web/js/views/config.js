// Ajustes: chave da Riot, contas, padrões do Estúdio, pastas e verificação do sistema.

import { api } from "../api.js";
import { $, esc, icon, openFolder, toast } from "../ui.js";

export default async function config({ view }) {
  view.innerHTML = `<div class="page"><div class="skeleton" style="height:300px"></div></div>`;
  let cfg = await api("/api/config");
  const draft = { ...cfg, contas: [...cfg.contas] };

  view.innerHTML = `
    <div class="page">
      <div class="page-head"><div><h1>Ajustes</h1><p>Chave da Riot, contas e os padrões do Estúdio.</p></div></div>
      <div class="settings">
        <section class="panel pad">
          <h3>API da Riot <span id="key-pill"></span></h3>
          <p class="sub">A chave de desenvolvimento vence a cada 24 h. Gere outra em <a href="https://developer.riotgames.com" target="_blank" rel="noopener">developer.riotgames.com</a>.</p>
          <div class="form">
            <label class="field"><span>Nova chave</span>
              <input type="password" id="key" placeholder="RGAPI-..." autocomplete="off" spellcheck="false">
              <small>Fica só no config.toml deste PC. Em branco mantém a atual.</small></label>
            <div class="field"><span>Contas (a sua primeiro; depois quem você assiste)</span>
              <div class="row"><input type="text" id="acc" placeholder="Nome#TAG"><button class="btn" id="acc-add">${icon("plus")}Adicionar</button></div>
              <div class="chips" id="accs"></div></div>
          </div>
        </section>

        <section class="panel pad">
          <h3>Estúdio</h3>
          <p class="sub">Como os lances viram trechos no "Gerar cortes" e como o vertical é exportado.</p>
          <div class="form">
            <label class="field"><span>Preset dos trechos novos</span><select id="preset">${cfg.presets.map((p) => `<option value="${p.id}">${esc(p.nome)}</option>`).join("")}</select></label>
            ${range("min_score", "Nota mínima no Gerar cortes", 0, 100, 1)}
            ${range("pre_seconds", "Segundos antes do lance", 3, 30, 1)}
            ${range("post_seconds", "Segundos depois do lance", 2, 20, 1)}
            ${range("merge_gap", "Juntar lances com menos de (s)", 3, 30, 1)}
            <div class="field"><span>Quadros por segundo do vertical</span>
              <div class="seg" id="fps"><button data-v="30">30 (mais rápido)</button><button data-v="60">60</button></div></div>
            <label class="switch"><input type="checkbox" id="fala"><span>Legendar a sua fala<small>Só com a faixa do microfone (faixa 2 no OBS).</small></span></label>
          </div>
        </section>

        <section class="panel pad">
          <h3>Pastas</h3>
          <p class="sub">No OBS, aponte a gravação para a pasta de gravações. Músicas: coloque arquivos .mp3/.wav na pasta de músicas para os presets com trilha.</p>
          <div class="form">
            ${["gravacoes", "cortes", "musicas"].map((k) => `<div class="path"><span class="muted" style="width:80px">${{ gravacoes: "Gravações", cortes: "Exportados", musicas: "Músicas" }[k]}</span><code title="${esc(cfg.pastas[k])}">${esc(cfg.pastas[k])}</code><button class="btn small" data-open="${k}">Abrir</button></div>`).join("")}
          </div>
        </section>

        <section class="panel pad">
          <h3>Sistema <button class="btn small ghost" id="check" style="margin-left:auto">${icon("refresh")}Verificar</button></h3>
          <p class="sub">ffmpeg, leitura do relógio, GPU, chave da Riot e quem escreve os posts.</p>
          <div class="checks" id="checks"><div class="skeleton" style="height:110px"></div></div>
        </section>

        <div class="save-bar"><button class="btn primary" id="save">${icon("check")}Salvar</button></div>
      </div>
    </div>`;

  function range(key, label, min, max, step) {
    return `<div class="range-row"><label for="r-${key}">${label}</label>
      <input type="range" id="r-${key}" data-k="${key}" min="${min}" max="${max}" step="${step}"><b id="v-${key}"></b></div>`;
  }

  const el = (id) => $(`#${id}`, view);
  function paint() {
    el("key-pill").innerHTML = cfg.chave ? '<span class="pill win">configurada</span>' : '<span class="pill loss">falta</span>';
    el("accs").innerHTML = draft.contas.length
      ? draft.contas.map((c, i) => `<button class="chip on" data-i="${i}">${i === 0 ? "★ " : ""}${esc(c)}<span class="x">✕</span></button>`).join("")
      : '<span class="dim">Nenhuma conta ainda.</span>';
    for (const k of ["min_score", "pre_seconds", "post_seconds", "merge_gap"]) {
      el(`r-${k}`).value = draft[k];
      el(`v-${k}`).textContent = draft[k];
    }
    el("preset").value = draft.preset_padrao;
    el("fala").checked = draft.fala;
    view.querySelectorAll("#fps button").forEach((b) => b.classList.toggle("on", Number(b.dataset.v) === draft.fps_vertical));
  }

  function addAccount() {
    const v = el("acc").value.trim();
    if (!v) return;
    if (!v.includes("#")) { toast('Use o formato "Nome#TAG"', "erro"); return; }
    if (!draft.contas.includes(v)) draft.contas.push(v);
    el("acc").value = "";
    paint();
  }
  el("acc-add").addEventListener("click", addAccount);
  el("acc").addEventListener("keydown", (e) => e.key === "Enter" && addAccount());
  el("accs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-i]"); if (!b) return;
    draft.contas.splice(Number(b.dataset.i), 1); paint();
  });
  view.querySelectorAll("input[type=range]").forEach((r) => r.addEventListener("input", () => {
    draft[r.dataset.k] = Number(r.value); el(`v-${r.dataset.k}`).textContent = r.value;
  }));
  el("preset").addEventListener("change", (e) => { draft.preset_padrao = e.target.value; });
  el("fala").addEventListener("change", (e) => { draft.fala = e.target.checked; });
  el("fps").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { draft.fps_vertical = Number(b.dataset.v); paint(); } });
  view.querySelectorAll("[data-open]").forEach((b) => b.addEventListener("click", () => openFolder({ alvo: b.dataset.open })));

  el("save").addEventListener("click", async () => {
    const body = { ...draft, chave: el("key").value.trim() };
    delete body.pastas; delete body.presets;
    try {
      cfg = await api("/api/config", { method: "POST", body });
      el("key").value = "";
      toast("Ajustes salvos");
      paint();
      checks();
    } catch (err) {
      toast(err.message, "erro");
    }
  });

  async function checks() {
    el("checks").innerHTML = `<div class="skeleton" style="height:110px"></div>`;
    try {
      const list = await api("/api/status");
      el("checks").innerHTML = list.map((c) =>
        `<div class="check ${c.ok ? "ok" : "bad"}">${icon(c.ok ? "check" : "alert")}<b>${esc(c.item)}</b><span>${esc(c.info)}</span></div>`).join("");
    } catch (err) {
      el("checks").innerHTML = `<div class="check bad">${icon("alert")}<b>Erro</b><span>${esc(err.message)}</span></div>`;
    }
  }
  el("check").addEventListener("click", checks);

  paint();
  checks();
}
