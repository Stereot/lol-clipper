// Início: as gravações. Abrir uma leva ao Estúdio (nada é cortado sozinho).

import { api, upload } from "../api.js";
import { $, esc, fmtBytes, fmtDate, fmtTime, h, icon, openFolder, resultPill, toast } from "../ui.js";

export default async function gravacoes({ view }) {
  view.innerHTML = `
    <div class="page">
      <div class="page-head">
        <div><h1>Gravações</h1><p>Abra uma partida no Estúdio para achar os lances e escolher os trechos.</p></div>
        <div class="acts">
          <button class="btn" id="pick">${icon("film")}Escolher arquivo…</button>
          <button class="btn ghost" id="folder">${icon("folder")}Pasta</button>
        </div>
      </div>
      <label class="drop" id="drop">
        <input type="file" accept="video/*,.mkv" hidden>
        ${icon("upload")}
        <div><b>Arraste a gravação aqui</b><br><span class="dim">.mkv ou .mp4 do OBS ou do NVIDIA App. Ela vai para a pasta de gravações e abre no Estúdio.</span></div>
      </label>
      <div class="uploads" id="uploads"></div>
      <div class="section-title">Na pasta e abertas recentemente</div>
      <div id="list"><div class="skeleton" style="height:180px"></div></div>
    </div>`;

  $("#folder", view).addEventListener("click", () => openFolder({ alvo: "gravacoes" }));
  $("#pick", view).addEventListener("click", async () => {
    toast("Abrindo o seletor de arquivos do Windows...");
    try {
      const { caminhos } = await api("/api/escolher", { method: "POST", body: {} });
      if (caminhos.length) openStudio({ caminho: caminhos[0] });
    } catch (err) { toast(err.message, "erro"); }
  });

  async function load() {
    const list = await api("/api/gravacoes");
    const box = $("#list", view);
    if (!list.length) {
      box.innerHTML = `<div class="panel empty">${icon("rec")}<h3>Nenhuma gravação ainda</h3>
        <p>No OBS, em Configurações › Saída › Gravação › Caminho, escolha a pasta de gravações (botão "Pasta" acima). Ou arraste um vídeo aqui.</p></div>`;
      return;
    }
    const table = h(`<table class="table"><thead><tr>
      <th>Gravação</th><th>Data</th><th>Duração</th><th>Tamanho</th><th>No Estúdio</th><th></th></tr></thead><tbody></tbody></table>`);
    for (const r of list) {
      const p = r.projeto;
      const info = p
        ? [p.campeao && `${esc(p.campeao)} ${resultPill(p.resultado)}`, p.lances != null ? `${p.lances} lances` : "lances não buscados",
          p.trechos ? `${p.trechos} trecho(s)` : ""].filter(Boolean).join('<span class="dim"> · </span>')
        : '<span class="dim">—</span>';
      const row = h(`<tr class="click">
        <td class="name" title="${esc(r.caminho)}">${esc(r.nome)}${r.fora ? ' <span class="pill">outra pasta</span>' : ""}</td>
        <td class="num">${fmtDate(r.modificado)}</td>
        <td class="num">${r.duracao ? fmtTime(r.duracao) : "gravando?"}</td>
        <td class="num">${fmtBytes(r.tamanho)}</td>
        <td>${info}</td>
        <td class="acts"><button class="btn small ${p ? "" : "primary"}">${p ? "Abrir" : "Abrir no Estúdio"}</button></td></tr>`);
      row.addEventListener("click", () => openStudio(r.fora ? { caminho: r.caminho } : { gravacao: r.nome }));
      $("tbody", table).append(row);
    }
    box.innerHTML = "";
    box.append(table);
  }

  // --- arrastar e soltar ---
  const drop = $("#drop", view);
  const input = $("input[type=file]", drop);
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => send(e.dataTransfer.files[0]));
  input.addEventListener("change", () => send(input.files[0]));

  async function send(file) {
    if (!file) return;
    const row = h(`<div class="panel pad" style="padding:10px 12px"><div class="row"><b style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(file.name)}</b><span class="muted">${fmtBytes(file.size)}</span></div><div class="progress"><i></i></div></div>`);
    $("#uploads", view).append(row);
    try {
      const res = await upload(file, (p) => { $(".progress i", row).style.width = `${p * 100}%`; });
      openStudio({ gravacao: res.nome });
    } catch (err) {
      toast(`${file.name}: ${err.message}`, "erro");
      row.remove();
    }
  }

  await load();
}

export async function openStudio(target) {
  try {
    const { id } = await api("/api/estudio/abrir", { method: "POST", body: target });
    location.hash = `#/estudio/${id}`;
  } catch (err) {
    toast(err.message, "erro");
  }
}
