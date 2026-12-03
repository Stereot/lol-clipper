// Exportados: os vídeos que saíram do Estúdio (e os cortes antigos), por partida.

import { api, kick, tasks } from "../api.js";
import { $, clipUrl, confirmDialog, esc, fmtDate, fmtTime, h, icon, modal, openFolder, resultPill, thumbUrl, toast } from "../ui.js";

export default async function exportados({ view, setTitle }) {
  view.innerHTML = `
    <div class="page">
      <div class="page-head">
        <div><h1>Exportados</h1><p>Prontos para postar ou levar a outro editor.</p></div>
        <div class="acts">
          <input type="search" id="q" placeholder="Buscar..." style="width:200px">
          <button class="btn ghost" id="folder">${icon("folder")}Pasta</button>
        </div>
      </div>
      <div id="list"><div class="skeleton" style="height:260px"></div></div>
    </div>`;
  $("#folder", view).addEventListener("click", () => openFolder({ alvo: "cortes" }));
  let clips = await api("/api/cortes");
  let q = "";

  function render() {
    const list = $("#list", view);
    const shown = clips.filter((c) => !q || [c.titulo, c.label, c.campeao, c.preset, c.nome].join(" ").toLowerCase().includes(q));
    if (!clips.length) {
      list.innerHTML = `<div class="panel empty">${icon("film")}<h3>Nada exportado ainda</h3><p>Abra uma gravação, escolha os trechos no Estúdio e exporte.</p></div>`;
      return;
    }
    list.innerHTML = shown.length ? "" : `<div class="empty"><h3>Nada com essa busca</h3></div>`;
    const groups = new Map();
    for (const c of shown) {
      if (!groups.has(c.pasta)) groups.set(c.pasta, []);
      groups.get(c.pasta).push(c);
    }
    for (const [pasta, items] of groups) {
      const first = items[0];
      items.sort((a, b) => a.inicio - b.inicio);
      const group = h(`
        <section class="group">
          <div class="group-head">
            <h3>${esc(first.campeao || pasta)}</h3>${resultPill(first.resultado)}
            <span class="dim">${fmtDate(first.data)} · ${items.length} vídeo(s)</span>
            <span style="margin-left:auto" class="row">
              ${first.estudio ? `<a class="btn small ghost" href="#/estudio/${first.estudio}">Abrir no Estúdio</a>` : ""}
              <button class="btn small ghost" data-a="pasta" title="Abrir a pasta">${icon("folder")}</button>
            </span>
          </div>
          <div class="grid"></div>
        </section>`);
      $("[data-a=pasta]", group).addEventListener("click", () => openFolder({ pasta }));
      items.forEach((c) => $(".grid", group).append(card(c)));
      list.append(group);
    }
  }

  function card(c) {
    const wide = c.formato === "original";
    const el = h(`
      <article class="clip ${wide ? "wide" : ""}" tabindex="0">
        <div class="thumb" style="background-image:url('${thumbUrl(c)}')">
          <video muted loop playsinline preload="none"></video>
          <span class="dur">${fmtTime(c.duracao)}</span>
        </div>
        <h4>${esc(c.titulo || c.label)}</h4>
        <p>${esc(c.preset || (c.modo ? c.modo : "corte automático"))}${c.post ? " · post pronto" : ""}</p>
      </article>`);
    const vid = $("video", el);
    el.addEventListener("mouseenter", () => {
      if (!c.arquivos.length) return;
      if (!vid.src) vid.src = clipUrl(c);
      vid.play().then(() => vid.classList.add("playing")).catch(() => {});
    });
    el.addEventListener("mouseleave", () => { vid.pause(); vid.classList.remove("playing"); });
    el.addEventListener("click", () => { vid.pause(); openPlayer(c, reload); });
    el.addEventListener("keydown", (e) => e.key === "Enter" && openPlayer(c, reload));
    return el;
  }

  async function reload() {
    clips = await api("/api/cortes");
    render();
  }

  $("#q", view).addEventListener("input", (e) => { q = e.target.value.toLowerCase(); render(); });
  const onChanged = (e) => { if (!e.detail || ["exportar", "post"].includes(e.detail.tipo)) reload(); };
  window.addEventListener("lol:changed", onChanged);
  render();
  return () => window.removeEventListener("lol:changed", onChanged);
}

function openPlayer(c, onChange) {
  const wide = c.formato === "original";
  const { box, close } = modal(`
    <video src="${clipUrl(c)}" controls autoplay playsinline></video>
    <div class="side">
      <div class="row">${resultPill(c.resultado)}${c.preset ? `<span class="pill">${esc(c.preset)}</span>` : ""}</div>
      <h2>${esc(c.titulo || c.label)}</h2>
      <dl>
        <dt>Campeão</dt><dd>${esc(c.campeao || "—")}</dd>
        <dt>Duração</dt><dd>${fmtTime(c.duracao)}</dd>
        <dt>Arquivo</dt><dd style="word-break:break-all">${esc(c.arquivos[0] || "—")}</dd>
        <dt>Lances</dt><dd>${c.momentos.map((m) => esc(m.label)).join(", ") || "—"}</dd>
      </dl>
      <div id="post"></div>
      <div class="acts">
        <a class="btn small" href="${clipUrl(c)}" download="${esc(c.arquivos[0] || "corte.mp4")}">${icon("download")}Baixar</a>
        <button class="btn small" data-a="folder">${icon("folder")}Pasta</button>
        <button class="btn small danger" data-a="delete">${icon("trash")}Excluir</button>
      </div>
    </div>`, { wide: wide ? "land" : true });

  let writing = false;
  function renderPost() {
    const p = c.post;
    const el = $("#post", box);
    if (writing) { el.innerHTML = `<span class="muted">Escrevendo o post...</span><div class="progress indeterminate"><i></i></div>`; return; }
    if (!p) {
      el.innerHTML = `<button class="btn small" data-a="post">${icon("sparkle")}Escrever post (título, legenda, hashtags)</button>`;
      return;
    }
    const tags = p.hashtags.map((t) => `#${t}`).join(" ");
    el.innerHTML = `
      <div class="chips" style="margin-bottom:6px">${p.titulos.map((t) => `<button class="chip" data-copy="${esc(t)}" title="Copiar">${esc(t)}</button>`).join("")}</div>
      <div class="postbox">${esc(p.legenda)}\n\n${esc(tags)}</div>
      <div class="row" style="margin-top:6px">
        <button class="btn small" data-a="copy">${icon("copy")}Copiar legenda + hashtags</button>
        <button class="btn small ghost" data-a="post">${icon("refresh")}Outro</button>
        <span class="dim" style="font-size:11.5px">${esc(p.feito_por)}</span>
      </div>`;
  }
  renderPost();

  box.addEventListener("click", async (e) => {
    const copy = e.target.closest("[data-copy]")?.dataset.copy;
    if (copy) { await navigator.clipboard.writeText(copy); toast("Título copiado"); return; }
    const a = e.target.closest("[data-a]")?.dataset.a;
    if (a === "copy") {
      await navigator.clipboard.writeText(`${c.post.legenda}\n\n${c.post.hashtags.map((t) => "#" + t).join(" ")}`);
      toast("Legenda copiada");
    }
    if (a === "post") {
      const { tarefa } = await api(`/api/cortes/${encodeURIComponent(c.pasta)}/${c.indice}/post`, { method: "POST" });
      writing = true; kick(); renderPost();
      const t = await tasks.wait(tarefa);
      writing = false;
      if (t.status === "ok") c.post = (await api(`/api/cortes/${encodeURIComponent(c.pasta)}/${c.indice}`)).post;
      renderPost();
    }
    if (a === "folder") openFolder({ pasta: c.pasta });
    if (a === "delete") {
      const ok = await confirmDialog("Excluir este vídeo?", `"${c.titulo || c.label}" sai da pasta de exportados. A gravação original continua onde está.`, "Excluir", true);
      if (!ok) return;
      const res = await fetch(`/api/cortes/${encodeURIComponent(c.pasta)}/${c.indice}`, { method: "DELETE" });
      if (res.ok) { toast("Excluído"); close(); onChange?.(); } else toast("Não consegui excluir", "erro");
    }
  });
}
