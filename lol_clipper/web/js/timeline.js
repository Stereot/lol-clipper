// Linha do tempo da gravação inteira: régua, miniaturas, onda do áudio, lances e trechos.
// Régua/miniaturas/onda são desenhadas num canvas do tamanho da área visível; lances e
// trechos são elementos posicionados em pixels (tempo × pixels por segundo).

import { esc } from "./ui.js";

const RULER = 22, FILM = 46, WAVE = 34;
const TOP_H = RULER + FILM + WAVE; // área de "arrastar para procurar"
const CAT_COLOR = {
  abate: "var(--c-abate)", assistencia: "var(--c-assistencia)", luta: "var(--c-luta)",
  objetivo: "var(--c-objetivo)", estrutura: "var(--c-estrutura)", morte: "var(--c-morte)",
};
const STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900];

export class Timeline {
  constructor(root, opts) {
    this.o = opts;
    this.duration = opts.duration;
    this.pps = 1;
    this.markers = [];
    this.trechos = [];
    this.selected = null;
    this.maps = {};
    this.playhead = 0;
    this.range = null;
    this.sprite = null;
    this.media = {};

    root.innerHTML = `
      <div class="tl-labels"><div>Tempo</div><div>Vídeo</div><div>Áudio</div><div>Lances</div><div>Trechos</div></div>
      <div class="tl-scroll">
        <div class="tl-content">
          <canvas class="tl-canvas" height="${TOP_H}"></canvas>
          <div class="tl-hit" title="Clique ou arraste para procurar"></div>
          <div class="tl-markers"></div>
          <div class="tl-trechos"></div>
          <div class="tl-sel" hidden></div>
          <div class="tl-playhead"></div>
        </div>
      </div>`;
    this.scroll = root.querySelector(".tl-scroll");
    this.content = root.querySelector(".tl-content");
    this.canvas = root.querySelector(".tl-canvas");
    this.ctx = this.canvas.getContext("2d");
    this.markersEl = root.querySelector(".tl-markers");
    this.trechosEl = root.querySelector(".tl-trechos");
    this.selEl = root.querySelector(".tl-sel");
    this.headEl = root.querySelector(".tl-playhead");

    this.scroll.addEventListener("scroll", () => this.draw());
    this.ro = new ResizeObserver(() => { this.layout(); });
    this.ro.observe(this.scroll);
    this._wheel();
    this._scrub(root.querySelector(".tl-hit"));
    this._trechoDrag();
    this.markersEl.addEventListener("click", (e) => {
      const m = this.markers[Number(e.target.closest(".tl-marker")?.dataset.i)];
      if (m) this.o.onMarker?.(m);
    });
    this.markersEl.addEventListener("dblclick", (e) => {
      const m = this.markers[Number(e.target.closest(".tl-marker")?.dataset.i)];
      if (m) this.o.onMarkerAdd?.(m);
    });
    this.fit();
  }

  destroy() { this.ro.disconnect(); }

  // --- dados ---

  setMedia(media, spriteUrl) {
    this.media = media || {};
    if (spriteUrl && media?.miniaturas) {
      const img = new Image();
      img.onload = () => { this.sprite = img; this.draw(); };
      img.src = spriteUrl;
    }
    this.draw();
  }

  setMarkers(list) {
    this.markers = list;
    this.markersEl.innerHTML = list.map((m, i) =>
      `<div class="tl-marker ${m.score < 9 ? "small" : ""}" data-i="${i}" style="background:${CAT_COLOR[m.cat] || "var(--muted)"}"
        title="${esc(m.label)} · ${this.o.clock(m.video)} · nota ${Math.round(m.score)}"></div>`).join("");
    this._placeMarkers();
  }

  setTrechos(list, selected, maps = this.maps) {
    this.trechos = list;
    this.selected = selected;
    this.maps = maps;
    this.trechosEl.innerHTML = list.map((t) => {
      const map = maps[t.id];
      const speed = map ? map.segmentos.map(([a, b, s]) => {
        const color = s === 0 ? "transparent" : s < 1 ? "var(--accent)" : s > 1 ? "#5d97cf" : "transparent";
        return `<i style="width:${((b - a) / (t.fim - t.inicio)) * 100}%;background:${color}"></i>`;
      }).join("") : "";
      const dur = map ? map.duracao : t.fim - t.inicio;
      return `<div class="tl-trecho ${t.id === selected ? "sel" : ""}" data-id="${t.id}">
        <div class="edge l"></div><div class="edge r"></div>
        <b>${esc(t.titulo || "Trecho")}</b><small>${dur.toFixed(1)} s · ${esc(this.o.presetName(t.preset))}</small>
        <div class="speed">${speed}</div></div>`;
    }).join("");
    this._placeTrechos();
  }

  setPlayhead(t, follow = false) {
    this.playhead = t;
    const x = t * this.pps;
    this.headEl.style.left = `${x}px`;
    if (follow) {
      const { scrollLeft, clientWidth } = this.scroll;
      if (x > scrollLeft + clientWidth - 30 || x < scrollLeft) this.scroll.scrollLeft = x - clientWidth * 0.15;
    }
  }

  setRange(a, b) {
    this.range = a != null && b != null && b > a ? [a, b] : null;
    this._placeRange();
  }

  // --- zoom ---

  fit() {
    const w = this.scroll.clientWidth || 800;
    this.minPps = w / Math.max(this.duration, 1);
    this.setPps(this.minPps);
  }

  setPps(pps, anchorT = null) {
    const before = anchorT != null ? anchorT * this.pps - this.scroll.scrollLeft : null;
    this.pps = Math.min(200, Math.max(this.minPps || 0.01, pps));
    this.layout();
    if (anchorT != null) this.scroll.scrollLeft = anchorT * this.pps - before;
  }

  zoomBy(f, anchorT = this.playhead) { this.setPps(this.pps * f, anchorT); }

  showRange(a, b) {
    const w = this.scroll.clientWidth;
    this.setPps(w / Math.max(b - a, 2) * 0.8);
    this.scroll.scrollLeft = a * this.pps - w * 0.1;
  }

  layout() {
    const w = this.scroll.clientWidth || 800;
    this.minPps = w / Math.max(this.duration, 1);
    if (this.pps < this.minPps) this.pps = this.minPps;
    this.content.style.width = `${Math.ceil(this.duration * this.pps)}px`;
    this.canvas.width = w;
    this.canvas.style.width = `${w}px`;
    this._placeMarkers();
    this._placeTrechos();
    this._placeRange();
    this.setPlayhead(this.playhead);
    this.draw();
  }

  _placeMarkers() {
    [...this.markersEl.children].forEach((el, i) => { el.style.left = `${this.markers[i].video * this.pps}px`; });
  }

  _placeTrechos() {
    [...this.trechosEl.children].forEach((el) => {
      const t = this.trechos.find((x) => x.id === el.dataset.id);
      if (!t) return;
      el.style.left = `${t.inicio * this.pps}px`;
      el.style.width = `${Math.max(6, (t.fim - t.inicio) * this.pps)}px`;
    });
  }

  _placeRange() {
    this.selEl.hidden = !this.range;
    if (this.range) {
      this.selEl.style.left = `${this.range[0] * this.pps}px`;
      this.selEl.style.width = `${(this.range[1] - this.range[0]) * this.pps}px`;
    }
  }

  // --- desenho ---

  draw() {
    const ctx = this.ctx, w = this.canvas.width, x0 = this.scroll.scrollLeft, pps = this.pps;
    ctx.clearRect(0, 0, w, TOP_H);
    // régua
    ctx.fillStyle = "#18191c";
    ctx.fillRect(0, 0, w, RULER);
    const step = STEPS.find((s) => s * pps >= 70) || 1800;
    const minor = step / 5;
    ctx.strokeStyle = "#3a3b41";
    ctx.fillStyle = "#8a8c92";
    ctx.font = "11px Segoe UI, system-ui, sans-serif";
    ctx.beginPath();
    for (let t = Math.floor(x0 / pps / minor) * minor; t * pps < x0 + w; t += minor) {
      const x = Math.round(t * pps - x0) + 0.5;
      const major = Math.abs(t / step - Math.round(t / step)) < 1e-6;
      ctx.moveTo(x, major ? 10 : 16);
      ctx.lineTo(x, RULER);
      if (major) ctx.fillText(this.o.clock(t), x + 4, 12);
    }
    ctx.stroke();
    // miniaturas
    ctx.fillStyle = "#0d0e10";
    ctx.fillRect(0, RULER, w, FILM);
    const m = this.media.miniaturas;
    if (this.sprite && m) {
      const tw = Math.round(FILM * 16 / 9);
      for (let x = Math.floor(x0 / tw) * tw; x < x0 + w; x += tw) {
        const t = (x + tw / 2) / pps;
        if (t > this.duration) break;
        const idx = Math.min(m.total - 1, Math.floor(t / m.intervalo));
        const sx = (idx % m.colunas) * m.largura, sy = Math.floor(idx / m.colunas) * m.altura;
        ctx.drawImage(this.sprite, sx, sy, m.largura, m.altura, x - x0, RULER, tw, FILM);
      }
    }
    // onda do áudio
    ctx.fillStyle = "#141518";
    ctx.fillRect(0, RULER + FILM, w, WAVE);
    const wave = this.media.onda;
    if (wave?.length) {
      ctx.fillStyle = "#4b4d55";
      const mid = RULER + FILM + WAVE / 2;
      for (let px = 0; px < w; px += 2) {
        const a = Math.floor(((x0 + px) / pps) / 0.25), b = Math.max(a + 1, Math.floor(((x0 + px + 2) / pps) / 0.25));
        if (a >= wave.length) break;
        let v = 0;
        for (let i = a; i < b && i < wave.length; i++) v = Math.max(v, wave[i]);
        const hh = Math.max(1, (v / 100) ** 1.6 * (WAVE - 6));
        ctx.fillRect(px, mid - hh / 2, 1.5, hh);
      }
    }
    ctx.fillStyle = "#2a2b30";
    ctx.fillRect(0, RULER - 1, w, 1);
    ctx.fillRect(0, RULER + FILM, w, 1);
  }

  // --- interação ---

  timeAt(clientX) {
    const r = this.scroll.getBoundingClientRect();
    return Math.min(this.duration, Math.max(0, (clientX - r.left + this.scroll.scrollLeft) / this.pps));
  }

  _wheel() {
    this.scroll.addEventListener("wheel", (e) => {
      if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return; // rolagem lateral normal
      e.preventDefault();
      this.zoomBy(e.deltaY < 0 ? 1.25 : 0.8, this.timeAt(e.clientX));
    }, { passive: false });
  }

  _scrub(hit) {
    hit.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      hit.setPointerCapture(e.pointerId);
      const move = (ev) => this.o.onSeek(this.timeAt(ev.clientX), true);
      const up = () => {
        hit.removeEventListener("pointermove", move);
        hit.removeEventListener("pointerup", up);
        this.o.onSeek(this.playhead, false);
      };
      hit.addEventListener("pointermove", move);
      hit.addEventListener("pointerup", up);
      move(e);
    });
  }

  _trechoDrag() {
    this.trechosEl.addEventListener("pointerdown", (e) => {
      const el = e.target.closest(".tl-trecho");
      if (!el) return;
      e.preventDefault();
      const t = this.trechos.find((x) => x.id === el.dataset.id);
      const kind = e.target.classList.contains("l") ? "l" : e.target.classList.contains("r") ? "r" : "move";
      const t0 = this.timeAt(e.clientX), a0 = t.inicio, b0 = t.fim;
      let moved = false;
      el.setPointerCapture(e.pointerId);
      const move = (ev) => {
        const d = this.timeAt(ev.clientX) - t0;
        if (!moved && Math.abs(d * this.pps) < 3) return;
        moved = true;
        if (kind === "l") t.inicio = Math.min(b0 - 1, Math.max(0, a0 + d));
        else if (kind === "r") t.fim = Math.max(a0 + 1, Math.min(this.duration, b0 + d));
        else {
          const len = b0 - a0;
          t.inicio = Math.min(this.duration - len, Math.max(0, a0 + d));
          t.fim = t.inicio + len;
        }
        this._placeTrechos();
        this.o.onTrechoChange(t, "live", kind);
      };
      const up = () => {
        el.removeEventListener("pointermove", move);
        el.removeEventListener("pointerup", up);
        if (moved) this.o.onTrechoChange(t, "commit", kind);
        else this.o.onSelect(t.id, this.timeAt(e.clientX));
      };
      el.addEventListener("pointermove", move);
      el.addEventListener("pointerup", up);
    });
  }
}
