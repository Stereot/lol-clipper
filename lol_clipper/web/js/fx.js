// Efeitos dos cortes no navegador: as mesmas contas de lol_clipper/effects.py e subtitles.py,
// para a prévia ao vivo bater com o vídeo renderizado.

export const FONTS = ["Arial Black", "Montserrat", "Anton", "Bebas Neue", "Poppins"];
export const FONT_CSS = {
  "Arial Black": '"Arial Black", "Segoe UI Black", sans-serif',
  "Montserrat": '"LC Montserrat", sans-serif',
  "Anton": '"LC Anton", sans-serif',
  "Bebas Neue": '"LC Bebas Neue", sans-serif',
  "Poppins": '"LC Poppins", sans-serif',
};
export const SWATCHES = ["#FFD700", "#FFFFFF", "#0AC8B9", "#FF4655", "#B57CFF", "#7CFF6B"];

// O render (effects.size_scale) deixa toda fonte com o mesmo "em" da Arial Black:
// em = tamanho ASS × 0,7091 (unitsPerEm / (winAscent + winDescent) da Arial Black).
// Tamanho CSS (em cqw da tela de 1080 px) equivalente a um tamanho ASS.
export function cssSize(assSize, font, scale = 1) {
  return `${((assSize / 1080) * 100 * 0.7091 * scale).toFixed(3)}cqw`;
}

const ZOOM_AMOUNT = 0.16;
const WORD_FADE = 0.14;
const clip01 = (x) => Math.min(1, Math.max(0, x));

// rel = segundos desde o instante do lance
export function zoomScale(rel) {
  return 1 + ZOOM_AMOUNT * clip01(rel / 0.12) * (1 - clip01((rel - 0.12) / 0.5));
}

export function flashAlpha(rel, strength) {
  if (rel >= 0 && rel < 0.05) return strength;
  if (rel >= 0.05 && rel < 0.11) return strength / 2;
  return 0;
}

// Palavras com tempo de um bloco; texto editado à mão (sem tempos) divide o bloco por igual.
export function blockWords(b) {
  const parts = b.t.split(/\s+/).filter(Boolean);
  if (b.w && b.w.length === parts.length) return b.w;
  const step = (b.e - b.s) / Math.max(parts.length, 1);
  return parts.map((w, i) => [b.s + i * step, b.s + (i + 1) * step, w]);
}

// HTML da legenda palavra a palavra no instante t (opacidade, desfoque e destaque).
export function wordsHtml(b, t, accent) {
  return blockWords(b).map(([ws, we, w]) => {
    const a = clip01((t - ws) / WORD_FADE);
    const color = accent && t >= ws && t < we ? accent : "#fff";
    return `<span style="opacity:${a.toFixed(2)};filter:blur(${((1 - a) * 0.6).toFixed(2)}cqw);color:${color}">${escapeHtml(w.toUpperCase())}</span>`;
  }).join(" ");
}

function escapeHtml(s) {
  return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
