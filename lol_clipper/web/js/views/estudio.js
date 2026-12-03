// Estúdio: a gravação inteira numa linha do tempo, os lances da Riot como marcadores e os
// trechos que você escolhe. Cada trecho tem um preset (Hype, Limpo...) e vira vídeo ao exportar.

import { api, kick, tasks } from "../api.js";
import { FONTS, FONT_CSS, Preview, SWATCHES, segmentAt, toOut } from "../preview.js";
import { Timeline } from "../timeline.js";
import { $, confirmDialog, esc, fmtTime, h, icon, modal, parseTime, resultPill, toast } from "../ui.js";

const CATS = [
  ["abate", "Abates"], ["assistencia", "Assistências"], ["luta", "Lutas"],
  ["objetivo", "Objetivos"], ["estrutura", "Estruturas"], ["morte", "Mortes"],
];
const GROUPS = [
  ["ritmo", "Ritmo", [
    ["parado", "range", "Velocidade fora da luta", 1, 3, 0.05, "×"],
    ["camera_lenta", "range", "Câmera lenta no lance", 0.25, 1, 0.05, "×"],
    ["antes", "range", "Lenta: antes do lance", 0, 3, 0.1, "s"],
    ["depois", "range", "Lenta: depois do lance", 0, 4, 0.1, "s"],
    ["corte_vazio", "range", "Pular parado maior que", 0, 15, 1, "s"],
  ]],
  ["destaque", "Destaque do lance", [
    ["zoom", "seg", "Zoom", ["nenhum", "punch", "suave"]],
    ["flash", "bool", "Flash"],
    ["tremor", "bool", "Tremor (com zoom punch)"],
    ["som", "bool", "Som de impacto"],
    ["intensidade", "range", "Intensidade", 0.2, 1.5, 0.05, "×"],
  ]],
  ["camera", "Câmera", [
    ["seguir", "bool", "Seguir a luta", "Acompanha as barras de vida na tela. Calculado ao exportar."],
    ["suavidade", "range", "Suavidade", 0, 1, 0.05, ""],
  ]],
  ["legenda", "Texto", [
    ["titulo", "bool", "Título no topo"],
    ["fala", "bool", "Legenda da sua fala", "Só com a faixa do microfone."],
    ["modo", "seg", "Legenda", ["blocos", "palavra"]],
    ["destaque", "bool", "Destacar a palavra falada"],
    ["fonte", "font", "Fonte"],
    ["cor", "color", "Cor"],
    ["tamanho", "range", "Tamanho", 0.5, 1.8, 0.05, "×"],
    ["altura", "range", "Altura da fala", 5, 60, 1, "%"],
    ["rotulo", "bool", "Rótulo da play no canto"],
  ]],
  ["audio", "Áudio", [
    ["jogo", "range", "Volume do jogo", 0, 2, 0.05, "×"],
    ["musica", "music", "Música"],
    ["musica_vol", "range", "Volume da música", 0, 1, 0.05, ""],
    ["abaixar_na_fala", "bool", "Abaixar a música quando você fala"],
  ]],
  ["transicao", "Transição", [
    ["fade_entrada", "range", "Fade de entrada", 0, 3, 0.1, "s"],
    ["fade_saida", "range", "Fade de saída", 0, 3, 0.1, "s"],
  ]],
];

const uid = () => Math.random().toString(36).slice(2, 10);
const clone = (x) => JSON.parse(JSON.stringify(x));
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

function merge(base, over) {
  const out = clone(base);
  for (const [k, v] of Object.entries(over || {})) {
    if (out[k] && typeof out[k] === "object" && !Array.isArray(out[k])) Object.assign(out[k], v);
    else if (k in out) out[k] = v;
  }
  return out;
}

export default async function estudio({ view, params, setTitle }) {
  const pid = params[0];
  view.className = "studio-host";
  view.innerHTML = `<div class="page"><div class="skeleton" style="height:420px"></div></div>`;
  let project = await api(`/api/estudio/${pid}`);
  let presets = (await api("/api/presets")).presets;
  let music = await api("/api/musicas").catch(() => ({ arquivos: [] }));
  setTitle(project.nome, "Estúdio");

  // --- estado ---
  let trechos = clone(project.trechos);
  let sel = null;
  const plans = {};
  let inPt = null, outPt = null;
  let mode = "fonte";
  let tab = trechos.length ? "trechos" : "lances";
  const filters = new Set(CATS.map(([c]) => c).filter((c) => c !== "morte"));
  const checked = new Set();
  let minScore = project.lances_cfg.min_score;

  const analysis = () => project.analises[project.analise] || null;
  const lances = () => analysis()?.lances || [];
  const presetName = (id) => presets[id]?.nome || id;
  const effective = (t) => merge(presets[t.preset] || presets.limpo, t.ajustes);
  function gameAt(v) {
    const a = analysis();
    if (!a?.relogio?.length) return null;
    let best = a.relogio[0];
    for (const r of a.relogio) if (Math.abs(r[0] - v) < Math.abs(best[0] - v)) best = r;
    return v - best[0] + best[1];
  }
  function clock(v) {
    const g = gameAt(v);
    return g == null || g < 0 ? fmtTime(v) : fmtTime(g);
  }
  const fromClock = (text) => {
    const g = parseTime(text);
    if (g == null) return null;
    const a = analysis();
    if (!a?.relogio?.length) return g;
    let best = a.relogio[0];
    for (const r of a.relogio) if (Math.abs(r[1] - g) < Math.abs(best[1] - g)) best = r;
    return g - best[1] + best[0];
  };

  view.innerHTML = `
    <div class="studio">
      <div class="viewer" id="viewer">
        <div class="viewer-mode seg" id="mode"><button data-v="fonte" class="on">Gravação</button><button data-v="previa">Prévia do trecho</button></div>
        <div class="viewer-info" id="vinfo"></div>
        <div class="screen" id="src-stage"><video id="vid" playsinline preload="auto"></video><div class="frame-guide" id="guide" hidden></div></div>
        <div class="screen stage-9" id="pv-stage" hidden><canvas width="540" height="960"></canvas>
          <div class="ov ov-title"></div><div class="ov ov-voice"></div><div class="ov ov-label" hidden></div></div>
        <div class="loading" id="loading"><div class="box"><div class="spin"></div><p id="loading-msg">Preparando o vídeo...</p><div class="progress"><i id="loading-bar"></i></div></div></div>
      </div>
      <div class="transport">
        <button class="btn icon primary" id="play" title="Tocar / pausar (espaço)">${icon("play")}</button>
        <span class="time" id="time"></span>
        <span class="sep"></span>
        <button class="btn small" id="mark-in" title="Marcar entrada (I)">Entrada <kbd>I</kbd></button>
        <button class="btn small" id="mark-out" title="Marcar saída (O)">Saída <kbd>O</kbd></button>
        <span class="inout" id="inout"></span>
        <button class="btn small" id="add" title="Criar trecho com a entrada/saída (Enter)">${icon("plus")}Trecho <kbd>Enter</kbd></button>
        <span class="sep"></span>
        <button class="btn small icon ghost" id="undo" title="Desfazer (Ctrl+Z)">${icon("undo")}</button>
        <button class="btn small icon ghost" id="redo" title="Refazer (Ctrl+Y)">${icon("redo")}</button>
        <span class="grow"></span>
        <span class="dim" id="saved" style="font-size:12px"></span>
        <button class="btn small ghost" id="zout" title="Afastar (-)">−</button>
        <button class="btn small ghost" id="zin" title="Aproximar (+)">+</button>
        <button class="btn small ghost" id="zfit" title="Ver a gravação inteira">Tudo</button>
      </div>
      <aside class="side">
        <div class="tabs" id="tabs">
          <button data-t="lances">Lances<span class="n" id="n-lances"></span></button>
          <button data-t="trechos">Trechos<span class="n" id="n-trechos"></span></button>
          <button data-t="editar">Editar</button>
        </div>
        <div class="side-body" id="side"></div>
        <div class="side-foot" id="foot" hidden></div>
      </aside>
      <div class="timeline" id="tl"></div>
    </div>`;

  const el = (id) => $(`#${id}`, view);
  const vid = el("vid");
  const preview = new Preview(el("pv-stage"), vid, project);
  const sfx = { impacto: new Audio("/sons/impacto.wav"), whoosh: new Audio("/sons/whoosh.wav") };
  const musicEl = new Audio();
  musicEl.loop = true;

  const tl = new Timeline(el("tl"), {
    duration: project.duracao,
    clock,
    presetName,
    onSeek: (t, scrubbing) => { seek(t); if (scrubbing) vid.pause(); },
    onMarker: (m) => { seek(Math.max(0, m.video - 3)); },
    onMarkerAdd: (m) => addAround(m),
    onSelect: (id, t) => { select(id); seek(t); },
    onTrechoChange: (t, phase) => {
      if (phase === "commit") { changed(); requestPlan(t); }
      if (t.id === sel) renderEditTimes();
    },
  });

  // --- vídeo ---

  let ready = false;
  function loadMedia() {
    const m = project.midia || {};
    if (!project.existe) {
      el("loading").hidden = false;
      el("loading-msg").textContent = "A gravação não está mais no lugar (foi movida ou apagada).";
      return;
    }
    tl.setMedia(m, m.miniaturas ? `/media/estudio/${pid}/miniaturas.jpg?v=${m.bytes}` : null);
    if (m.proxy && !vid.getAttribute("src")) {
      vid.src = `/media/estudio/${pid}/proxy.mp4?v=${m.bytes}`;
      vid.addEventListener("loadeddata", () => { ready = true; el("loading").hidden = true; sizeStages(); }, { once: true });
      vid.addEventListener("error", () => { el("loading-msg").textContent = "O navegador não conseguiu tocar este vídeo."; }, { once: true });
    }
    if (!m.proxy) el("loading").hidden = false;
  }

  const offTasks = tasks.on((list) => {
    const prep = list.find((j) => j.tipo === "preparar" && j.id === project.preparando);
    if (prep && !ready) {
      el("loading-msg").textContent = prep.status === "fila" ? "Na fila para preparar o vídeo..." : prep.etapa;
      el("loading-bar").style.width = `${Math.round(prep.progresso * 100)}%`;
    }
  });

  async function reloadProject() {
    const fresh = await api(`/api/estudio/${pid}`);
    project = { ...fresh, trechos: project.trechos };
    lastT = -1;
    loadMedia();
    tl.setMarkers(lances());
    renderSide();
  }
  const onChanged = (e) => {
    const t = e.detail;
    if (!t || t.projeto !== pid) return;
    if (t.tipo === "preparar" || t.tipo === "lances") reloadProject();
    if (t.tipo === "exportar" && t.status === "ok") {
      toast(`Exportado: ${t.resultado.arquivos.length} vídeo(s)`);
    }
  };
  window.addEventListener("lol:changed", onChanged);

  function sizeStages() {
    const r = el("viewer").getBoundingClientRect();
    const W = r.width - 20, H = r.height - 20;
    const fit = (ratio) => { let w = W, hh = w / ratio; if (hh > H) { hh = H; w = hh * ratio; } return [w, hh]; };
    const [w1, h1] = fit(16 / 9);
    Object.assign(el("src-stage").style, { width: `${w1}px`, height: `${h1}px` });
    const land = preview.plan?.preset?.formato === "original";
    const [w2, h2] = fit(land ? 16 / 9 : 9 / 16);
    Object.assign(el("pv-stage").style, { width: `${w2}px`, height: `${h2}px` });
  }
  const ro = new ResizeObserver(sizeStages);
  ro.observe(el("viewer"));

  const cur = () => vid.currentTime || 0;
  function seek(t) {
    t = clamp(t, 0, project.duracao - 0.05);
    if (ready) vid.currentTime = t;
    tl.setPlayhead(t);
    lastT = -1;
  }

  function setMode(m) {
    mode = m;
    view.querySelectorAll("#mode button").forEach((b) => b.classList.toggle("on", b.dataset.v === m));
    const pv = m === "previa";
    el("pv-stage").hidden = !pv;
    el("src-stage").style.visibility = pv ? "hidden" : "visible";
    el("src-stage").style.position = pv ? "absolute" : "relative";
    if (!pv) { vid.playbackRate = 1; preview.clearText(); musicEl.pause(); }
    if (pv && !sel) toast("Selecione um trecho para ver a prévia", "erro");
    if (pv && sel) { const t = trecho(sel); if (cur() < t.inicio || cur() > t.fim) seek(t.inicio); }
    sizeStages();
  }
  el("mode").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) setMode(b.dataset.v); });

  function togglePlay() {
    if (!ready) return;
    if (vid.paused) {
      if (mode === "previa" && sel) {
        const t = trecho(sel);
        if (cur() < t.inicio - 0.05 || cur() >= t.fim - 0.05) seek(t.inicio);
      }
      vid.play();
    } else vid.pause();
  }
  vid.addEventListener("play", () => { el("play").innerHTML = icon("pause"); syncMusic(); });
  vid.addEventListener("pause", () => { el("play").innerHTML = icon("play"); musicEl.pause(); });
  el("play").addEventListener("click", togglePlay);

  // --- quadro a quadro ---

  let raf = 0, lastT = -1, lastOut = null, nearIdx = -1;
  function tick() {
    raf = requestAnimationFrame(tick);
    if (!ready) return;
    let t = cur();
    const playing = !vid.paused;
    const tr = sel ? trecho(sel) : null;
    const plan = tr ? plans[tr.id] : null;

    if (mode === "previa" && tr && plan) {
      if (playing) {
        if (t >= tr.fim - 0.02) { seek(tr.inicio); t = tr.inicio; lastOut = null; syncMusic(); }
        const seg = segmentAt(plan.segmentos, t - tr.inicio);
        if (seg && seg[2] === 0) { seek(tr.inicio + seg[1] + 0.01); syncMusic(); return; }
        const rate = seg ? seg[2] : 1;
        if (Math.abs(vid.playbackRate - rate) > 0.01) vid.playbackRate = rate;
        // sons do destaque na prévia
        const out = toOut(plan.segmentos, t - tr.inicio);
        const pr = preview.plan?.preset;
        if (out != null && lastOut != null && pr?.destaque.som) {
          for (const hh of preview.hits || []) if (lastOut < hh.out && out >= hh.out) { sfx.impacto.currentTime = 0; sfx.impacto.play().catch(() => {}); }
        }
        lastOut = out;
      }
      preview.draw(t);
    } else if (vid.playbackRate !== 1) vid.playbackRate = 1;

    if (t === lastT && !playing) return;
    lastT = t;
    tl.setPlayhead(t, playing);
    const inGame = analysis() && gameAt(t) >= 0;
    el("time").innerHTML = inGame ? `<b>${clock(t)}</b> de jogo <span class="dim">· vídeo ${fmtTime(t, 1)}</span>`
      : `<b>${fmtTime(t, 1)}</b> <span class="dim">${analysis() ? "· antes do jogo" : "do vídeo"}</span>`;
    guide(t);
    // lance mais perto do cursor em destaque na lista
    const list = lances();
    let near = -1;
    for (let i = 0; i < list.length; i++) if (Math.abs(list[i].video - t) < 2.5) { near = i; break; }
    if (near !== nearIdx) {
      nearIdx = near;
      view.querySelectorAll(".lance").forEach((r) => r.classList.toggle("near", Number(r.dataset.i) === near));
    }
  }
  raf = requestAnimationFrame(tick);

  // Moldura do enquadramento vertical por cima da gravação (trecho selecionado).
  function guide(t) {
    const g = el("guide");
    const tr = sel ? trecho(sel) : null;
    const pr = tr ? effective(tr) : null;
    if (!tr || mode !== "fonte" || pr.formato !== "vertical" || pr.layout === "blur" || t < tr.inicio || t > tr.fim) { g.hidden = true; return; }
    const ratio = pr.layout === "crop" ? 9 / 16 : 4 / 5;
    const wFrac = (ratio * 9) / 16;
    let cx = 0.5;
    const cam = plans[tr.id]?.camera;
    if (pr.camera.seguir && cam?.length) cx = preview._camera.call({ plan: { camera: cam } }, t)[0];
    const left = clamp(cx - wFrac / 2, 0, 1 - wFrac);
    g.hidden = false;
    g.style.left = `${left * 100}%`;
    g.style.width = `${wFrac * 100}%`;
  }

  function syncMusic() {
    const tr = sel ? trecho(sel) : null;
    const plan = tr ? plans[tr.id] : null;
    if (mode !== "previa" || !plan?.musica || vid.paused) { musicEl.pause(); return; }
    const url = `/media/musicas/${encodeURIComponent(plan.musica)}`;
    if (!musicEl.src.endsWith(url)) musicEl.src = url;
    const out = toOut(plan.segmentos, cur() - tr.inicio) || 0;
    musicEl.volume = clamp(effective(tr).audio.musica_vol, 0, 1);
    musicEl.currentTime = musicEl.duration ? out % musicEl.duration : out;
    musicEl.play().catch(() => {});
  }

  // --- trechos ---

  const trecho = (id) => trechos.find((t) => t.id === id);

  function select(id, { focusTab = true } = {}) {
    sel = id;
    tl.setTrechos(trechos, sel, plans);
    if (id && focusTab) tab = "editar";
    renderSide();
    if (id) requestPlan(trecho(id));
    else { preview.set(null, null); preview.clearText(); }
  }

  function newTrecho(a, b, titulo = "") {
    const t = { id: uid(), inicio: Math.max(0, a), fim: Math.min(project.duracao, b), titulo, preset: project.preset_padrao || "limpo", ajustes: {}, lance: null };
    trechos.push(t);
    trechos.sort((x, y) => x.inicio - y.inicio);
    return t;
  }

  function addAround(m) {
    const c = project.lances_cfg;
    const t = newTrecho(m.video - c.pre_seconds, m.video + c.post_seconds, m.label);
    changed();
    select(t.id);
    seek(t.inicio);
  }

  function addFromMarks() {
    let a = inPt, b = outPt;
    if (a == null || b == null || b - a < 1) {
      const c = project.lances_cfg;
      a = cur() - c.pre_seconds; b = cur() + c.post_seconds;
    }
    const inside = lances().filter((m) => m.video >= a && m.video <= b);
    const head = inside.reduce((x, m) => (!x || m.score >= x.score ? m : x), null);
    const t = newTrecho(a, b, head?.label || "");
    inPt = outPt = null;
    tl.setRange(null, null);
    renderInOut();
    changed();
    select(t.id);
  }

  function removeTrecho(id) {
    trechos = trechos.filter((t) => t.id !== id);
    delete plans[id];
    checked.delete(id);
    if (sel === id) sel = null;
    changed();
    select(sel, { focusTab: false });
    if (tab === "editar" && !sel) tab = "trechos";
    renderSide();
  }

  // Gerar cortes: agrupa os lances visíveis (filtros) e cria um trecho por grupo bom.
  function generate() {
    const c = project.lances_cfg;
    const ms = lances().filter((m) => filters.has(m.cat)).sort((a, b) => a.video - b.video);
    const groups = [];
    for (const m of ms) {
      const g = groups[groups.length - 1];
      if (g && m.video - g[g.length - 1].video <= c.merge_gap) g.push(m); else groups.push([m]);
    }
    // Janelas dos grupos bons; janelas que se encostam viram um trecho só.
    const wins = [];
    for (const g of groups) {
      const score = g.reduce((s2, m) => s2 + m.score, 0);
      if (score < minScore) continue;
      const a = g[0].video - c.pre_seconds, b = g[g.length - 1].video + c.post_seconds;
      const last = wins[wins.length - 1];
      if (last && a <= last.b + 1 && b - last.a <= c.max_duration) { last.b = b; last.ms.push(...g); }
      else wins.push({ a, b, ms: [...g] });
    }
    let made = 0;
    for (const w of wins) {
      if (w.b - w.a > c.max_duration) w.a = w.b - c.max_duration;
      const overlaps = trechos.some((t) => Math.min(t.fim, w.b) - Math.max(t.inicio, w.a) > (w.b - w.a) / 2);
      if (overlaps) continue;
      const head = w.ms.reduce((x, m) => (!x || m.score >= x.score ? m : x), null);
      newTrecho(w.a, w.b, head.label);
      made++;
    }
    if (!made) { toast("Nenhum grupo de lances novo passou da nota mínima", "erro"); return; }
    changed();
    toast(`${made} trecho(s) criado(s)`);
    tab = "trechos";
    tl.setTrechos(trechos, sel, plans);
    renderSide();
    for (const t of trechos) if (!plans[t.id]) requestPlan(t);
  }

  // --- plano (mapa de velocidade) de cada trecho, calculado no servidor ---

  const planTimers = {};
  function requestPlan(t) {
    if (!t) return;
    clearTimeout(planTimers[t.id]);
    planTimers[t.id] = setTimeout(async () => {
      try {
        const plan = await api(`/api/estudio/${pid}/plano`, { method: "POST", body: t });
        if (!trecho(t.id)) return;
        plans[t.id] = plan;
        tl.setTrechos(trechos, sel, plans);
        if (t.id === sel) {
          preview.set(trecho(t.id), { ...plan, preset: effective(trecho(t.id)) });
          sizeStages();
          renderPlanInfo();
        }
        if (tab === "trechos") renderSide();
      } catch { /* trecho inválido enquanto arrasta */ }
    }, 120);
  }

  // --- desfazer / salvar ---

  let history = [JSON.stringify(trechos)], hIdx = 0, saveTimer = null;
  function changed() {
    const s = JSON.stringify(trechos);
    if (s !== history[hIdx]) {
      history = history.slice(0, hIdx + 1);
      history.push(s);
      if (history.length > 150) history.shift();
      hIdx = history.length - 1;
    }
    paintUndo();
    tl.setTrechos(trechos, sel, plans);
    el("n-trechos").textContent = trechos.length || "";
    el("saved").textContent = "salvando...";
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, 500);
  }
  async function save() {
    try {
      await api(`/api/estudio/${pid}`, { method: "PUT", body: { trechos } });
      el("saved").textContent = "salvo";
    } catch (err) {
      el("saved").textContent = "não salvou";
      toast(err.message, "erro");
    }
  }
  function restore(i) {
    hIdx = i;
    trechos = JSON.parse(history[i]);
    if (sel && !trecho(sel)) sel = null;
    paintUndo();
    tl.setTrechos(trechos, sel, plans);
    for (const t of trechos) requestPlan(t);
    renderSide();
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, 300);
  }
  const undo = () => hIdx > 0 && restore(hIdx - 1);
  const redo = () => hIdx < history.length - 1 && restore(hIdx + 1);
  function paintUndo() {
    el("undo").disabled = hIdx === 0;
    el("redo").disabled = hIdx >= history.length - 1;
  }
  el("undo").addEventListener("click", undo);
  el("redo").addEventListener("click", redo);

  // --- entrada/saída ---

  function renderInOut() {
    el("inout").textContent = inPt != null || outPt != null
      ? `${inPt != null ? clock(inPt) : "--"} → ${outPt != null ? clock(outPt) : "--"}${inPt != null && outPt != null ? ` (${(outPt - inPt).toFixed(1)} s)` : ""}` : "";
    tl.setRange(inPt, outPt);
  }
  const markIn = () => { inPt = cur(); if (outPt != null && outPt <= inPt) outPt = null; renderInOut(); };
  const markOut = () => { outPt = cur(); if (inPt != null && inPt >= outPt) inPt = null; renderInOut(); };
  el("mark-in").addEventListener("click", markIn);
  el("mark-out").addEventListener("click", markOut);
  el("add").addEventListener("click", addFromMarks);
  el("zin").addEventListener("click", () => tl.zoomBy(1.5));
  el("zout").addEventListener("click", () => tl.zoomBy(1 / 1.5));
  el("zfit").addEventListener("click", () => tl.fit());

  // --- painel lateral ---

  let footHandler = null;
  el("foot").addEventListener("click", (e) => footHandler?.(e));
  el("side").addEventListener("click", onTrechosClick);
  el("tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    tab = b.dataset.t;
    renderSide();
  });

  function renderSide() {
    view.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.t === tab));
    el("n-lances").textContent = analysis() ? lances().length : "";
    el("n-trechos").textContent = trechos.length || "";
    const side = el("side"), foot = el("foot");
    foot.hidden = true;
    foot.innerHTML = "";
    footHandler = null;
    if (tab === "lances") renderLances(side);
    else if (tab === "trechos") renderTrechos(side, foot);
    else renderEdit(side, foot);
  }

  // Lances
  function renderLances(side) {
    const a = analysis();
    const busy = Object.values(tasks.list).some((j) => j.tipo === "lances" && j.projeto === pid && (j.status === "fila" || j.status === "rodando"));
    if (!a) {
      side.innerHTML = `
        <div class="side-sec">
          <h4>Lances da partida</h4>
          <p class="muted" style="margin:0">O lol-clipper lê o relógio do jogo no vídeo, acha a partida na API da Riot e marca na linha do tempo cada abate, assistência, luta e objetivo.</p>
          <button class="btn primary" id="find" ${busy ? "disabled" : ""}>${busy ? '<span class="spin"></span>Buscando...' : `${icon("search")}Buscar lances`}</button>
          ${findOptions()}
        </div>
        <div class="side-sec"><p class="dim" style="margin:0">Sem a Riot também dá: marque a entrada (<kbd>I</kbd>) e a saída (<kbd>O</kbd>) na linha do tempo e crie o trecho (<kbd>Enter</kbd>).</p></div>`;
      $("#find", side).addEventListener("click", () => findLances(side));
      return;
    }
    const list = lances();
    const counts = Object.fromEntries(CATS.map(([c]) => [c, list.filter((m) => m.cat === c).length]));
    const shown = list.map((m, i) => ({ m, i })).filter(({ m }) => filters.has(m.cat));
    side.innerHTML = `
      <div class="side-sec">
        <div class="match">
          <div class="row"><b>${esc(a.campeao || "Todos os jogadores")}</b>${resultPill(a.resultado)}${a.kda ? `<span class="muted">${a.kda.join("/")}</span>` : ""}</div>
          <span class="dim">${esc(a.partida)} · ${esc(a.foco)}</span>
          ${project.analises.length > 1 ? `<select id="which">${project.analises.map((x, i) => `<option value="${i}" ${i === project.analise ? "selected" : ""}>${esc(x.partida)} · ${esc(x.campeao || "")}</option>`).join("")}</select>` : ""}
        </div>
        <div class="chips" id="filters">${CATS.map(([c, name]) => `<button class="chip ${filters.has(c) ? "on" : ""}" data-c="${c}"><i style="background:var(--c-${c})"></i>${name} <span class="dim">${counts[c]}</span></button>`).join("")}</div>
      </div>
      <div class="side-sec">
        <h4>Gerar cortes</h4>
        <div class="range-row"><label for="minsc">Nota mínima do grupo</label><input type="range" id="minsc" min="0" max="60" step="1" value="${minScore}"><b id="minsc-v">${minScore}</b></div>
        <div class="row"><button class="btn" id="gen">${icon("wand")}Criar trechos dos lances visíveis</button></div>
        <span class="dim" style="font-size:11.5px">Lances a menos de ${project.lances_cfg.merge_gap} s viram um trecho só. Os filtros acima valem aqui.</span>
      </div>
      <div class="lances">${shown.map(({ m, i }) => {
        const used = trechos.some((t) => m.video >= t.inicio && m.video <= t.fim);
        return `<div class="lance ${used ? "used" : ""}" data-i="${i}" title="${used ? "Já está num trecho" : "Clique para ir · + cria um trecho"}">
          <i style="background:var(--c-${m.cat})"></i><span class="tc">${clock(m.video)}</span>
          <span class="lbl">${esc(m.label)}</span><span class="sc">${Math.round(m.score)}</span>
          <button class="btn small icon ghost add" data-add="${i}" title="Criar trecho">${icon("plus")}</button></div>`;
      }).join("") || '<div class="empty">Nenhum lance com esses filtros.</div>'}</div>
      <div class="side-sec"><button class="btn small ghost" id="refind">${icon("refresh")}Buscar de novo</button></div>`;
    $("#filters", side).addEventListener("click", (e) => {
      const b = e.target.closest("[data-c]"); if (!b) return;
      filters.has(b.dataset.c) ? filters.delete(b.dataset.c) : filters.add(b.dataset.c);
      tl.setMarkers(lances().filter((m) => filters.has(m.cat)));
      renderSide();
    });
    $("#minsc", side).addEventListener("input", (e) => { minScore = Number(e.target.value); $("#minsc-v", side).textContent = minScore; });
    $("#gen", side).addEventListener("click", generate);
    $("#which", side)?.addEventListener("change", async (e) => {
      project.analise = Number(e.target.value);
      await api(`/api/estudio/${pid}`, { method: "PUT", body: { analise: project.analise } });
      tl.setMarkers(lances().filter((m) => filters.has(m.cat)));
      renderSide();
    });
    $(".lances", side).addEventListener("click", (e) => {
      const add = e.target.closest("[data-add]");
      if (add) { addAround(list[Number(add.dataset.add)]); return; }
      const row = e.target.closest(".lance");
      if (row) seek(Math.max(0, list[Number(row.dataset.i)].video - 3));
    });
    $("#refind", side).addEventListener("click", () => {
      project.analises = [];
      renderSide();
    });
  }

  function findOptions() {
    return `<details><summary class="dim" style="cursor:pointer">Opções</summary>
      <div class="form" style="margin-top:10px">
        <label class="switch"><input type="checkbox" id="o-todos"><span>Lances de todos os jogadores<small>Para vídeo de espectador.</small></span></label>
        <label class="field"><span>Focar em outra conta</span><input type="text" id="o-jogador" placeholder="Nome#TAG"></label>
        <label class="field"><span>ID da partida</span><input type="text" id="o-partida" placeholder="automático (ex.: BR1_3288524447)"></label>
        <label class="field"><span>Sincronia manual</span><input type="text" id="o-sinc" placeholder="VÍDEO=JOGO, ex. 1:05=26:05"><small>Só se o relógio do jogo não for lido.</small></label>
      </div></details>`;
  }

  async function findLances(side) {
    const opcoes = {
      todos: $("#o-todos", side)?.checked, jogador: $("#o-jogador", side)?.value.trim(),
      partida: $("#o-partida", side)?.value.trim(), sincronia: $("#o-sinc", side)?.value.trim(),
    };
    try {
      await api(`/api/estudio/${pid}/lances`, { method: "POST", body: opcoes });
      kick();
      setTimeout(renderSide, 300);
    } catch (err) { toast(err.message, "erro"); }
  }

  // Trechos
  function renderTrechos(side, foot) {
    if (!trechos.length) {
      side.innerHTML = `<div class="empty"><h3>Nenhum trecho ainda</h3><p>Use "Gerar cortes" na aba Lances, o + de um lance, ou marque entrada/saída (<kbd>I</kbd>/<kbd>O</kbd>) e aperte <kbd>Enter</kbd>.</p></div>`;
      return;
    }
    side.innerHTML = `<div class="trechos">${trechos.map((t) => {
      const plan = plans[t.id];
      const done = project.exportados?.[`${t.id}:preset`];
      return `<div class="trecho-row ${t.id === sel ? "sel" : ""}" data-id="${t.id}">
        <input type="checkbox" data-check="${t.id}" ${checked.has(t.id) ? "checked" : ""}>
        <div><b>${esc(t.titulo || "Trecho")}</b><small>${clock(t.inicio)} · ${(plan ? plan.duracao : t.fim - t.inicio).toFixed(1)} s · ${esc(presetName(t.preset))}${done ? " · exportado" : ""}</small></div>
        <button class="btn small icon ghost danger" data-del="${t.id}" title="Remover trecho">${icon("trash")}</button></div>`;
    }).join("")}</div>`;
    foot.hidden = false;
    const n = checked.size || trechos.length;
    foot.innerHTML = `
      <div class="row"><label class="switch" style="flex:1"><input type="checkbox" id="all" ${checked.size === trechos.length ? "checked" : ""}><span>${checked.size ? `${checked.size} selecionado(s)` : "Todos"}</span></label></div>
      <button class="btn primary" data-exp="preset">${icon("download")}Exportar ${n} trecho(s)</button>
      <div class="row"><button class="btn small" data-exp="cru" style="flex:1" title="Mesma resolução, sem efeitos, todas as faixas de áudio">Original (cru)</button>
      <button class="btn small" data-exp="compilado" style="flex:1" title="Junta tudo num vídeo 16:9">Compilado 16:9</button></div>`;
    $("#all", foot).addEventListener("change", (e) => {
      checked.clear();
      if (e.target.checked) trechos.forEach((t) => checked.add(t.id));
      renderSide();
    });
    footHandler = (e) => {
      const b = e.target.closest("[data-exp]");
      if (b) exportTrechos(checked.size ? [...checked] : trechos.map((t) => t.id), b.dataset.exp);
    };
  }
  function onTrechosClick(e) {
    if (tab !== "trechos") return;
    const chk = e.target.closest("[data-check]");
    if (chk) { chk.checked ? checked.add(chk.dataset.check) : checked.delete(chk.dataset.check); e.stopPropagation(); renderSide(); return; }
    const del = e.target.closest("[data-del]");
    if (del) { removeTrecho(del.dataset.del); return; }
    const row = e.target.closest(".trecho-row");
    if (row) { const t = trecho(row.dataset.id); select(t.id); seek(t.inicio); }
  }

  async function exportTrechos(ids, modo) {
    clearTimeout(saveTimer);
    await save();
    try {
      await api(`/api/estudio/${pid}/exportar`, { method: "POST", body: { trechos: ids, modo } });
      kick();
      toast(modo === "compilado" ? "Compilado na fila" : `${ids.length} trecho(s) na fila para exportar`);
    } catch (err) { toast(err.message, "erro"); }
  }

  // Editar (trecho selecionado)
  function renderEdit(side, foot) {
    const t = sel ? trecho(sel) : null;
    if (!t) {
      side.innerHTML = `<div class="empty"><h3>Nenhum trecho selecionado</h3><p>Clique num trecho na linha do tempo ou na aba Trechos.</p></div>`;
      return;
    }
    const pr = effective(t);
    const inside = lances().filter((m) => m.video >= t.inicio && m.video <= t.fim);
    const titles = [...new Set(inside.map((m) => m.label))].slice(0, 6);
    side.innerHTML = `
      <div class="side-sec">
        <label class="field"><span>Título</span><input type="text" id="e-title" maxlength="40" value="${esc(t.titulo)}" placeholder="Sem título"></label>
        ${titles.length ? `<div class="chips">${titles.map((x) => `<button class="chip ${t.titulo === x ? "on" : ""}" data-title="${esc(x)}">${esc(x)}</button>`).join("")}</div>` : ""}
        <div class="row">
          <label class="field" style="flex:1"><span>Início</span><input type="text" id="e-in"></label>
          <label class="field" style="flex:1"><span>Fim</span><input type="text" id="e-out"></label>
        </div>
        <div class="row wrap">
          <button class="btn small" id="e-in-here">Início no cursor</button>
          <button class="btn small" id="e-out-here">Fim no cursor</button>
          <button class="btn small ${t.lance != null ? "on" : ""}" id="e-lance" title="O instante que ganha câmera lenta, zoom e som (L)">${icon("flag")}${t.lance != null ? `Lance ${clock(t.lance)}` : "Marcar lance (L)"}</button>
        </div>
        <span class="dim" id="plan-info" style="font-size:12px"></span>
      </div>
      <div class="side-sec">
        <h4>Estilo</h4>
        <div class="presets">${Object.entries(presets).map(([id, p]) => `
          <button class="preset ${id === t.preset ? "on" : ""}" data-preset="${id}"><b>${esc(p.nome)}</b><small>${esc(p.descricao)}</small></button>`).join("")}</div>
        <div class="row wrap">
          <div class="seg" id="e-formato"><button data-v="vertical">Vertical 9:16</button><button data-v="original">Original 16:9</button></div>
          <div class="seg" id="e-layout" ${pr.formato === "original" ? "hidden" : ""}><button data-v="zoom">Zoom</button><button data-v="crop">Crop</button><button data-v="blur">Blur</button></div>
        </div>
      </div>
      ${GROUPS.map(([g, name, ctrls]) => `
        <details class="grp" data-g="${g}" ${openGroups.has(g) ? "open" : ""}><summary>${name}${Object.keys(t.ajustes?.[g] || {}).length ? '<span class="mod">ajustado</span>' : ""}</summary>
          <div class="body">${ctrls.map((c) => control(g, c, pr[g][c[0]])).join("")}</div></details>`).join("")}
      <div class="side-sec" style="border-top:1px solid var(--line)">
        <div class="row wrap">
          <button class="btn small ghost" id="e-reset" ${Object.keys(t.ajustes || {}).length ? "" : "disabled"}>Voltar ao preset</button>
          <button class="btn small ghost" id="e-save">Salvar como preset…</button>
          ${presets[t.preset]?.usuario ? `<button class="btn small ghost danger" id="e-delpreset">Apagar preset</button>` : ""}
        </div>
      </div>`;
    renderEditTimes();
    renderPlanInfo();
    view.querySelectorAll("#e-formato button").forEach((b) => b.classList.toggle("on", b.dataset.v === pr.formato));
    view.querySelectorAll("#e-layout button").forEach((b) => b.classList.toggle("on", b.dataset.v === pr.layout));

    foot.hidden = false;
    foot.innerHTML = `
      <button class="btn primary" data-exp="preset">${icon("download")}Exportar este trecho</button>
      <div class="row"><button class="btn small" data-exp="cru" style="flex:1">Original (cru)</button>
      <button class="btn small danger" id="e-del" style="flex:1">${icon("trash")}Remover</button></div>`;
    footHandler = (e) => {
      const b = e.target.closest("[data-exp]");
      if (b) exportTrechos([t.id], b.dataset.exp);
      if (e.target.closest("#e-del")) removeTrecho(t.id);
    };

    $("#e-title", side).addEventListener("input", (e) => { t.titulo = e.target.value.toUpperCase(); e.target.value = t.titulo; edited(t, false); });
    side.querySelectorAll("[data-title]").forEach((b) => b.addEventListener("click", () => { t.titulo = b.dataset.title; edited(t); }));
    const setTime = (key, v) => {
      if (v == null) return;
      if (key === "inicio") t.inicio = clamp(v, 0, t.fim - 1); else t.fim = clamp(v, t.inicio + 1, project.duracao);
      if (t.lance != null && (t.lance < t.inicio || t.lance > t.fim)) t.lance = null;
      edited(t);
    };
    $("#e-in", side).addEventListener("change", (e) => setTime("inicio", fromClock(e.target.value)));
    $("#e-out", side).addEventListener("change", (e) => setTime("fim", fromClock(e.target.value)));
    $("#e-in-here", side).addEventListener("click", () => setTime("inicio", cur()));
    $("#e-out-here", side).addEventListener("click", () => setTime("fim", cur()));
    $("#e-lance", side).addEventListener("click", () => toggleLance(t));
    side.querySelectorAll("[data-preset]").forEach((b) => b.addEventListener("click", () => { t.preset = b.dataset.preset; t.ajustes = {}; edited(t); }));
    $("#e-formato", side).addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) setAdj(t, null, "formato", b.dataset.v); });
    $("#e-layout", side).addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) setAdj(t, null, "layout", b.dataset.v); });
    side.querySelectorAll("details.grp").forEach((d) => d.addEventListener("toggle", () => { d.open ? openGroups.add(d.dataset.g) : openGroups.delete(d.dataset.g); }));
    side.querySelectorAll("[data-ctl]").forEach((input) => {
      const [g, k] = input.dataset.ctl.split(".");
      const ev = input.type === "range" || input.type === "color" ? "input" : "change";
      input.addEventListener(ev, () => {
        let v = input.type === "checkbox" ? input.checked : input.type === "range" ? Number(input.value) : input.value;
        if (input.type === "range") $(`[data-val="${g}.${k}"]`, side).textContent = fmtVal(v, input.dataset.unit);
        setAdj(t, g, k, v, input.type !== "range" && input.type !== "color");
      });
      if (ev === "input") input.addEventListener("change", () => changed());
    });
    side.querySelectorAll("[data-seg]").forEach((box) => box.addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      const [g, k] = box.dataset.seg.split(".");
      setAdj(t, g, k, b.dataset.v);
    }));
    side.querySelectorAll("[data-sw]").forEach((b) => b.addEventListener("click", () => {
      const [g, k] = b.dataset.sw.split(".");
      setAdj(t, g, k, b.dataset.c);
    }));
    $("#e-reset", side).addEventListener("click", () => { t.ajustes = {}; edited(t); });
    $("#e-save", side).addEventListener("click", () => savePreset(t));
    $("#e-delpreset", side)?.addEventListener("click", async () => {
      if (!(await confirmDialog("Apagar este preset?", `"${presets[t.preset].nome}" sai da lista. Os trechos que usam ele voltam ao Limpo.`, "Apagar", true))) return;
      const id = t.preset;
      presets = (await api(`/api/presets?id=${encodeURIComponent(id)}`, { method: "DELETE" })).presets;
      for (const x of trechos) if (x.preset === id) x.preset = "limpo";
      edited(t);
    });
  }
  const openGroups = new Set(["ritmo"]);

  function fmtVal(v, unit) {
    return unit === "%" ? `${Math.round(v)}%` : unit === "s" ? `${Number(v).toFixed(1)} s` : unit === "×" ? `${Number(v).toFixed(2)}×` : Number(v).toFixed(2);
  }

  function control(g, [k, type, label, a, b, step, unit], value) {
    const id = `${g}.${k}`;
    if (type === "range") {
      return `<div class="range-row"><label>${label}</label><input type="range" data-ctl="${id}" data-unit="${unit}" min="${a}" max="${b}" step="${step}" value="${value}"><b data-val="${id}">${fmtVal(value, unit)}</b></div>`;
    }
    if (type === "bool") {
      return `<label class="switch"><input type="checkbox" data-ctl="${id}" ${value ? "checked" : ""}><span>${label}${a ? `<small>${a}</small>` : ""}</span></label>`;
    }
    if (type === "seg") {
      const names = { nenhum: "Nenhum", punch: "Rápido", suave: "Suave", blocos: "Blocos", palavra: "Palavra a palavra" };
      return `<div class="field"><span>${label}</span><div class="seg" data-seg="${id}">${a.map((o) => `<button data-v="${o}" class="${o === value ? "on" : ""}">${names[o] || o}</button>`).join("")}</div></div>`;
    }
    if (type === "font") {
      return `<label class="field"><span>${label}</span><select data-ctl="${id}">${FONTS.map((f) => `<option value="${f}" ${f === value ? "selected" : ""} style="font-family:${FONT_CSS[f].replace(/"/g, "'")}">${f}</option>`).join("")}</select></label>`;
    }
    if (type === "color") {
      return `<div class="field"><span>${label}</span><div class="swatches">${SWATCHES.map((c) => `<button class="swatch ${c === value ? "on" : ""}" data-sw="${id}" data-c="${c}" style="background:${c}"></button>`).join("")}<input type="color" data-ctl="${id}" value="${value.toLowerCase()}"></div></div>`;
    }
    if (type === "music") {
      const opts = [["", "Sem música"], ["auto", "Uma da pasta (sorteada por trecho)"], ...music.arquivos.map((f) => [f, f])];
      return `<label class="field"><span>${label}</span><select data-ctl="${id}">${opts.map(([v, n]) => `<option value="${esc(v)}" ${v === value ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>
        ${music.arquivos.length ? "" : `<small>Coloque .mp3/.wav na pasta de músicas (Ajustes › Pastas) para usar trilha.</small>`}</label>`;
    }
    return "";
  }

  // Ajuste de um campo do preset: guarda só a diferença em relação ao preset escolhido.
  function setAdj(t, g, k, v, rerender = true) {
    const base = presets[t.preset] || presets.limpo;
    t.ajustes = t.ajustes || {};
    if (g == null) {
      if (base[k] === v) delete t.ajustes[k]; else t.ajustes[k] = v;
    } else {
      t.ajustes[g] = t.ajustes[g] || {};
      if (base[g][k] === v) delete t.ajustes[g][k]; else t.ajustes[g][k] = v;
      if (!Object.keys(t.ajustes[g]).length) delete t.ajustes[g];
    }
    edited(t, rerender);
  }

  function edited(t, rerender = true) {
    changed();
    requestPlan(t);
    if (plans[t.id]) preview.set(t, { ...plans[t.id], preset: effective(t) });
    if (rerender) renderSide();
  }

  function renderEditTimes() {
    const t = sel ? trecho(sel) : null;
    if (!t || tab !== "editar") return;
    const a = $("#e-in", view), b = $("#e-out", view);
    if (a && document.activeElement !== a) a.value = clock(t.inicio);
    if (b && document.activeElement !== b) b.value = clock(t.fim);
    renderPlanInfo();
  }

  function renderPlanInfo() {
    const t = sel ? trecho(sel) : null;
    const box = $("#plan-info", view);
    if (!t || !box) return;
    const p = plans[t.id];
    const src = t.fim - t.inicio;
    box.textContent = p ? `Gravação: ${src.toFixed(1)} s → vídeo final: ${p.duracao.toFixed(1)} s${p.impactos.length ? ` · ${p.impactos.length} destaque(s)` : ""}` : `${src.toFixed(1)} s`;
  }

  function toggleLance(t) {
    t.lance = t.lance != null && Math.abs(t.lance - cur()) < 0.2 ? null : clamp(cur(), t.inicio, t.fim);
    edited(t);
  }

  function savePreset(t) {
    const { box, close } = modal(`
      <h2>Salvar como preset</h2><p class="sub">Guarda o estilo deste trecho (${esc(presetName(t.preset))} + seus ajustes) para usar em outros.</p>
      <label class="field"><span>Nome</span><input type="text" id="pname" maxlength="40" placeholder="ex.: Meu hype"></label>
      <div class="foot"><button class="btn ghost" data-a="no">Cancelar</button><button class="btn primary" data-a="ok">Salvar</button></div>`);
    $("#pname", box).focus();
    box.addEventListener("click", async (e) => {
      const a = e.target.closest("[data-a]")?.dataset.a;
      if (a === "no") close();
      if (a !== "ok") return;
      const nome = $("#pname", box).value.trim();
      if (!nome) return;
      try {
        const r = await api("/api/presets", { method: "POST", body: { nome, base: t.preset, ajustes: t.ajustes } });
        presets = r.presets;
        t.preset = r.id;
        t.ajustes = {};
        close();
        toast(`Preset "${nome}" salvo`);
        edited(t);
      } catch (err) { toast(err.message, "erro"); }
    });
  }

  // --- atalhos ---

  function onKey(e) {
    if (e.target.closest?.("input, textarea, select") || document.querySelector(".modal-back")) return;
    if (e.ctrlKey || e.metaKey) {
      const k = e.key.toLowerCase();
      if (k === "z" && !e.shiftKey) { e.preventDefault(); undo(); }
      else if ((k === "z" && e.shiftKey) || k === "y") { e.preventDefault(); redo(); }
      return;
    }
    const k = e.key;
    if (e.code === "Space") { e.preventDefault(); togglePlay(); }
    else if (k === "i" || k === "I") markIn();
    else if (k === "o" || k === "O") markOut();
    else if (k === "Enter") { e.preventDefault(); addFromMarks(); }
    else if ((k === "Delete" || k === "Backspace") && sel) removeTrecho(sel);
    else if ((k === "l" || k === "L") && sel) toggleLance(trecho(sel));
    else if (k === "p" || k === "P") setMode(mode === "previa" ? "fonte" : "previa");
    else if (k === "ArrowLeft") { e.preventDefault(); seek(cur() - (e.shiftKey ? 5 : 1)); }
    else if (k === "ArrowRight") { e.preventDefault(); seek(cur() + (e.shiftKey ? 5 : 1)); }
    else if (k === ",") seek(cur() - 1 / 30);
    else if (k === ".") seek(cur() + 1 / 30);
    else if (k === "+" || k === "=") tl.zoomBy(1.5);
    else if (k === "-") tl.zoomBy(1 / 1.5);
    else if (k === "Escape") { inPt = outPt = null; renderInOut(); if (sel) select(null, { focusTab: false }); }
  }
  document.addEventListener("keydown", onKey);

  // --- início ---

  tl.setMarkers(lances().filter((m) => filters.has(m.cat)));
  tl.setTrechos(trechos, sel, plans);
  paintUndo();
  renderSide();
  loadMedia();
  for (const t of trechos) requestPlan(t);
  el("saved").textContent = trechos.length ? "salvo" : "";

  return () => {
    cancelAnimationFrame(raf);
    document.removeEventListener("keydown", onKey);
    window.removeEventListener("lol:changed", onChanged);
    offTasks();
    ro.disconnect();
    tl.destroy();
    clearTimeout(saveTimer);
    if (JSON.stringify(trechos) !== history[0] || hIdx) save();
    vid.pause(); vid.removeAttribute("src"); vid.load();
    musicEl.pause();
  };
}
