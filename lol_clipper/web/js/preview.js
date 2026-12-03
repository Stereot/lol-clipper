// Prévia do preset no navegador: mesmas contas do lol_clipper/edit.py (mapa de velocidade,
// câmera, layout, zoom/tremor/flash, fades, legenda no tempo de saída), desenhadas num canvas
// a partir do vídeo do Estúdio.

const ZOOM = { punch: [0.16, 0.12, 0, 0.5], suave: [0.09, 0.4, 0.4, 1.2] };
const clip01 = (x) => Math.min(1, Math.max(0, x));

export const FONT_CSS = {
  "Arial Black": '"Arial Black", "Segoe UI Black", sans-serif',
  "Montserrat": '"LC Montserrat", sans-serif',
  "Anton": '"LC Anton", sans-serif',
  "Bebas Neue": '"LC Bebas Neue", sans-serif',
  "Poppins": '"LC Poppins", sans-serif',
};
export const FONTS = Object.keys(FONT_CSS);
export const SWATCHES = ["#FFD700", "#FFFFFF", "#C8A24A", "#5D97CF", "#CF6B5B", "#7CFF6B"];

// Segundo do trecho -> segundo do vídeo final (null se caiu numa parte cortada).
export function toOut(segs, t) {
  let acc = 0;
  for (const [a, b, s] of segs) {
    if (t < a) break;
    if (t <= b) return s === 0 ? null : acc + (t - a) / s;
    if (s > 0) acc += (b - a) / s;
  }
  return segs.length && t >= segs[segs.length - 1][1] ? acc : null;
}

export function segmentAt(segs, t) {
  return segs.find(([a, b]) => t >= a && t < b) || null;
}

// Igual a subtitles.blocks_from_words.
export function blocksFromWords(words, perLine, duration) {
  const chunks = [];
  for (const w of words) {
    const last = chunks[chunks.length - 1];
    if (last && last.length < perLine && w[0] - last[last.length - 1][1] < 0.6) last.push(w);
    else chunks.push([w]);
  }
  return chunks.map((c, i) => {
    let end = c[c.length - 1][1] + 0.15;
    if (i + 1 < chunks.length) end = Math.min(end, chunks[i + 1][0][0]);
    return { s: c[0][0], e: Math.min(end, duration), t: c.map((w) => w[2]).join(" ").toUpperCase(), w: c };
  });
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

export class Preview {
  // stage: elemento com canvas + .ov-title/.ov-voice/.ov-label dentro
  constructor(stage, video, project) {
    this.stage = stage;
    this.video = video;
    this.p = project;
    this.canvas = stage.querySelector("canvas");
    this.ctx = this.canvas.getContext("2d");
    this.small = Object.assign(document.createElement("canvas"), { width: 36, height: 64 });
    this.sctx = this.small.getContext("2d");
    this.ov = { title: stage.querySelector(".ov-title"), voice: stage.querySelector(".ov-voice"), label: stage.querySelector(".ov-label") };
    this.plan = null;
    this.trecho = null;
    this.lastVoice = "";
  }

  set(trecho, plan) {
    this.trecho = trecho;
    this.plan = plan;
    if (!plan) return;
    const pr = plan.preset;
    const land = pr.formato === "original";
    this.stage.classList.toggle("land", land);
    const [w, h] = land ? [960, 540] : [540, 960];
    if (this.canvas.width !== w) { this.canvas.width = w; this.canvas.height = h; }
    this.hits = plan.impactos.map((x) => ({ ...x, out: toOut(plan.segmentos, x.t) })).filter((x) => x.out != null);
    const words = (plan.fala || []).map(([a, b, w]) => [toOut(plan.segmentos, a - trecho.inicio), toOut(plan.segmentos, b - trecho.inicio), w])
      .filter(([a, b]) => a != null && b != null && b > a);
    this.blocks = pr.legenda.fala ? blocksFromWords(words, 3, plan.duracao) : [];
    this._style();
  }

  _style() {
    const pr = this.plan.preset, leg = pr.legenda, land = pr.formato === "original";
    const resX = land ? 1920 : 1080, unit = land ? 0.72 : 1;
    // tamanho ASS final -> cqw do palco (mesma conta de subtitles.build_ass + effects.size_scale)
    const cq = (base) => `${((base * leg.tamanho * unit) / resX * 100 * 0.7091).toFixed(3)}cqw`;
    const font = FONT_CSS[leg.fonte] || FONT_CSS.Montserrat;
    Object.assign(this.ov.title.style, { fontFamily: font, color: leg.cor, fontSize: cq(96), top: land ? "13.3%" : "10.4%" });
    Object.assign(this.ov.voice.style, { fontFamily: font, fontSize: cq(76), bottom: `${land ? leg.altura * 0.45 : leg.altura}%` });
    Object.assign(this.ov.label.style, { fontFamily: font, fontSize: cq(46) });
  }

  // Câmera: centro (0..1) interpolado no tempo da gravação.
  _camera(t) {
    const cam = this.plan.camera;
    if (!cam?.length) return [0.5, 0.5];
    let i = cam.findIndex((c) => c[0] > t);
    if (i === -1) return [cam[cam.length - 1][1], cam[cam.length - 1][2]];
    if (i === 0) return [cam[0][1], cam[0][2]];
    const [ta, xa, ya] = cam[i - 1], [tb, xb, yb] = cam[i];
    const k = (t - ta) / Math.max(1e-3, tb - ta);
    return [xa + (xb - xa) * k, ya + (yb - ya) * k];
  }

  _window(vw, vh) {
    const pr = this.plan.preset;
    if (pr.formato === "vertical" && pr.layout === "crop") return [vh * 9 / 16, vh];
    if (pr.formato === "vertical" && pr.layout === "zoom") return [vh * 4 / 5, vh];
    return pr.camera.seguir ? [vw / 1.15, vh / 1.15] : [vw, vh];
  }

  draw(t) {
    const v = this.video, ctx = this.ctx, W = this.canvas.width, H = this.canvas.height;
    const vw = v.videoWidth, vh = v.videoHeight;
    if (!vw || !this.plan || !this.trecho) return;
    const pr = this.plan.preset, d = pr.destaque;
    const rel = t - this.trecho.inicio;
    const o = toOut(this.plan.segmentos, Math.min(Math.max(rel, 0), this.trecho.fim - this.trecho.inicio));
    const out = o ?? 0;

    // janela da câmera (pixels do vídeo)
    let [cw, ch] = this._window(vw, vh);
    let [cx, cy] = pr.camera.seguir ? this._camera(t) : [0.5, 0.5];
    const sx = Math.min(Math.max(cx * vw - cw / 2, 0), vw - cw), sy = Math.min(Math.max(cy * vh - ch / 2, 0), vh - ch);

    // zoom de impacto + tremor (no quadro final)
    let z = 1, shakeX = 0, shakeY = 0;
    if (d.zoom !== "nenhum" && this.hits.length) {
      const [amount, rise, hold, decay] = ZOOM[d.zoom];
      let env = 0;
      for (const h of this.hits) env += clip01((out - h.out) / rise) * (1 - clip01((out - h.out - rise - hold) / decay));
      z = 1 + amount * d.intensidade * clip01(env);
      if (d.tremor && d.zoom === "punch" && this.hits.some((h) => out >= h.out && out <= h.out + 0.35)) {
        shakeX = (W * (z - 1) / 2) * 0.85 * Math.sin(out * 97);
        shakeY = (H * (z - 1) / 2) * 0.85 * Math.cos(out * 83);
      }
    }
    ctx.save();
    ctx.setTransform(z, 0, 0, z, (W / 2) * (1 - z) - shakeX, (H / 2) * (1 - z) - shakeY);
    if (pr.formato === "original") {
      ctx.drawImage(v, sx, sy, cw, ch, 0, 0, W, H);
    } else {
      // fundo desfocado (reduz e amplia, como no ffmpeg)
      const k = Math.max(36 / vw, 64 / vh);
      this.sctx.drawImage(v, (vw - 36 / k) / 2, (vh - 64 / k) / 2, 36 / k, 64 / k, 0, 0, 36, 64);
      ctx.filter = "blur(10px) brightness(.8)";
      ctx.drawImage(this.small, -30, -30, W + 60, H + 60);
      ctx.filter = "none";
      if (pr.layout === "crop") {
        ctx.drawImage(v, sx, sy, cw, ch, 0, 0, W, H);
      } else if (pr.layout === "zoom") {
        const dh = W * 5 / 4;
        ctx.drawImage(v, sx, sy, cw, ch, 0, (H - dh) / 2, W, dh);
      } else {
        const dh = W * ch / cw;
        ctx.drawImage(v, sx, sy, cw, ch, 0, (H - dh) / 2, W, dh);
      }
    }
    ctx.restore();

    // flash
    if (d.flash) {
      const s = Math.min(0.9, 0.85 * d.intensidade);
      for (const h of this.hits) {
        const r = out - h.out;
        const a = r >= 0 && r < 0.05 ? s : r >= 0.05 && r < 0.11 ? s / 2 : 0;
        if (a) { ctx.fillStyle = `rgba(255,255,255,${a})`; ctx.fillRect(0, 0, W, H); }
      }
    }
    // fades
    const tr = pr.transicao, total = this.plan.duracao;
    let black = 0;
    if (tr.fade_entrada > 0 && out < tr.fade_entrada) black = 1 - out / tr.fade_entrada;
    if (tr.fade_saida > 0 && out > total - tr.fade_saida) black = Math.max(black, (out - (total - tr.fade_saida)) / tr.fade_saida);
    if (black > 0) { ctx.fillStyle = `rgba(0,0,0,${clip01(black)})`; ctx.fillRect(0, 0, W, H); }

    // textos
    const leg = pr.legenda;
    this.ov.title.textContent = leg.titulo ? (this.trecho.titulo || "") : "";
    this.ov.label.textContent = leg.rotulo ? (this.plan.rotulo || "") : "";
    this.ov.label.hidden = !leg.rotulo || !this.plan.rotulo;
    const b = this.blocks.find((x) => out >= x.s - 0.03 && out < x.e);
    let voice = "";
    if (b) {
      if (leg.modo === "palavra") {
        voice = b.w.map(([ws, we, w]) => {
          const a = clip01((out - ws) / 0.14);
          const color = leg.destaque && out >= ws && out < we ? leg.cor : "#fff";
          return `<span style="opacity:${a.toFixed(2)};color:${color}">${escapeHtml(w.toUpperCase())}</span>`;
        }).join(" ");
      } else voice = escapeHtml(b.t);
    }
    if (voice !== this.lastVoice) { this.ov.voice.innerHTML = voice; this.lastVoice = voice; }
  }

  clearText() {
    this.ov.title.textContent = "";
    this.ov.voice.innerHTML = "";
    this.ov.label.textContent = "";
    this.lastVoice = "";
  }
}
