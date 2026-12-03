"""Legendas estilo TikTok em ASS: título do evento no topo e fala transcrita embaixo."""

import os
import sys
import types
from pathlib import Path

import numpy as np

# Frases que o Whisper "inventa" em trechos sem fala (vícios de treino com legendas da internet).
_HALLUCINATIONS = (
    "amara.org", "legendas pela comunidade", "inscreva-se", "obrigado por assistir",
    "legendado por", "transcrição por",
)

_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {res_x}
PlayResY: {res_y}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Title,{font},{title_size},{accent},&H000000FF,&H00000000,&H64000000,{bold},0,0,0,100,100,2,0,1,7,3,8,60,60,{title_margin},1
Style: Voice,{font},{voice_size},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,{bold},0,0,0,100,100,0,0,1,6,2,2,80,80,{voice_margin},1
Style: Hook,{font},{hook_size},&H00FFFFFF,&H000000FF,&H00000000,&H96000000,{bold},0,0,0,100,100,2,0,1,8,4,5,70,70,0,1
Style: Label,{font},{label_size},&H00FFFFFF,&H000000FF,&H8C000000,&H8C000000,{bold},0,0,0,100,100,1,0,3,12,0,7,{label_margin},60,{label_margin},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

# Palavra a palavra: cada uma entra com fade + desfoque no instante em que é falada.
_WORD_FADE_MS = 140


def _ts(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


class Transcriber:
    """Carrega o modelo Whisper uma vez e reaproveita entre os cortes."""

    def __init__(self, scfg: dict):
        self.language = scfg["language"]
        self.model, self.device = _load_model(
            scfg["model"], scfg.get("device", "auto"), scfg.get("compute_type", "auto"))

    def words(self, audio: np.ndarray) -> list[tuple[float, float, str]]:
        if not audio.size:
            return []
        try:
            return self._words(audio)
        except RuntimeError as e:
            # Alguns erros de GPU só aparecem na hora de transcrever (cuBLAS ausente, VRAM cheia).
            if self.device != "cuda":
                raise
            print(f"  ! Whisper falhou na GPU ({e}). Usando CPU com 'small'.")
            self.model, self.device = _cpu_model(), "cpu"
            return self._words(audio)

    def _words(self, audio: np.ndarray) -> list[tuple[float, float, str]]:
        segments, _ = self.model.transcribe(
            audio,
            language=self.language,
            word_timestamps=True,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        words = []
        for seg in segments:
            if any(h in seg.text.lower() for h in _HALLUCINATIONS):
                continue
            for w in seg.words or []:
                text = w.word.strip()
                if text:
                    words.append((w.start, w.end, text))
        return words


def _add_cuda_dlls() -> None:
    # cuBLAS/cuDNN instalados via pip (nvidia-cublas-cu12, nvidia-cudnn-cu12) ficam em
    # site-packages/nvidia/*/bin; o Windows só acha essas DLLs se registrarmos as pastas.
    try:
        import nvidia
    except ImportError:
        return
    for base in nvidia.__path__:
        for bin_dir in Path(base).glob("*/bin"):
            os.add_dll_directory(str(bin_dir))
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


def _load_model(model: str, device: str, compute_type: str):
    # O faster-whisper importa o PyAV só para abrir arquivos. Em PCs com Smart App
    # Control a DLL do PyAV é bloqueada; como passamos o áudio já decodificado pelo
    # ffmpeg, um módulo vazio no lugar dele é suficiente.
    try:
        import av  # noqa: F401
    except ImportError:
        for name in [n for n in sys.modules if n == "av" or n.startswith("av.")]:
            del sys.modules[name]
        sys.modules["av"] = types.ModuleType("av")

    _add_cuda_dlls()
    import ctranslate2
    from faster_whisper import WhisperModel

    if device == "auto":
        device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
    if compute_type == "auto":
        # int8_float16 cabe o "medium" com folga nos 4 GB de uma GTX 1650.
        compute_type = "int8_float16" if device == "cuda" else "int8"
    print(f"  Carregando Whisper '{model}' ({device}, {compute_type})...")
    try:
        return WhisperModel(model, device=device, compute_type=compute_type), device
    except Exception as e:  # VRAM insuficiente, CUDA ausente...
        if device != "cuda":
            raise
        print(f"  ! GPU indisponível para o Whisper ({e}). Usando CPU com 'small'.")
        return _cpu_model(), "cpu"


def _cpu_model():
    from faster_whisper import WhisperModel
    return WhisperModel("small", device="cpu", compute_type="int8")


def blocks_from_words(words: list[tuple[float, float, str]], words_per_line: int,
                      duration: float) -> list[tuple[float, float, str]]:
    """Agrupa palavras em blocos curtos (início, fim, TEXTO); uma pausa longa também quebra o bloco."""
    chunks: list[list[tuple[float, float, str]]] = []
    for w in words:
        if chunks and len(chunks[-1]) < words_per_line and w[0] - chunks[-1][-1][1] < 0.6:
            chunks[-1].append(w)
        else:
            chunks.append([w])

    # Cada bloco: [início, fim, TEXTO, [[início, fim, palavra], ...]] (tempos do corte).
    blocks = []
    for i, chunk in enumerate(chunks):
        end = chunk[-1][1] + 0.15
        if i + 1 < len(chunks):
            end = min(end, chunks[i + 1][0][0])
        blocks.append([chunk[0][0], min(end, duration), " ".join(w[2] for w in chunk).upper(),
                       [[w[0], w[1], w[2]] for w in chunk]])
    return blocks


def block_words(block) -> list:
    """Palavras com tempo de um bloco. Bloco sem tempos (texto editado à mão): divide por igual."""
    start, end, text = block[0], block[1], block[2]
    words = block[3] if len(block) > 3 and block[3] else None
    if words and len(words) == len(text.split()):
        return words
    parts = text.split()
    step = (end - start) / max(len(parts), 1)
    return [[start + i * step, start + (i + 1) * step, w] for i, w in enumerate(parts)]


def build_ass(path: Path, duration: float, title: str | None, blocks: list, efeitos: dict | None = None,
              res: tuple[int, int] = (1080, 1920), label: str | None = None) -> None:
    """Título no topo, fala embaixo, hook no meio e (opcional) um rótulo pequeno no canto.
    res = resolução do vídeo final: (1080, 1920) vertical ou a da gravação (horizontal)."""
    from . import effects

    fx = effects.normalize(efeitos, effects.DEFAULTS) if efeitos is not None else {
        **effects.DEFAULTS, "legenda": "blocos", "fonte": "Arial Black", "destaque": False}
    font, _, bold, _ = effects.FONTS[fx["fonte"]]
    width, height = res
    # Os tamanhos foram pensados para a tela vertical de 1080 de largura; na horizontal o
    # texto acompanha a altura e fica um pouco menor (a tela é vista de longe, inteira).
    unit = width / 1080 if height >= width else 0.72 * height / 1080
    k = fx["tamanho"] * effects.size_scale(fx["fonte"]) * unit
    accent = effects.ass_color(fx["cor"])
    altura = fx["altura"] if height >= width else fx["altura"] * 0.45
    lines = [_HEADER.format(
        res_x=width, res_y=height,
        font=font, bold=-1 if bold else 0, accent=accent,
        title_size=round(96 * k), voice_size=round(76 * k), hook_size=round(104 * k),
        label_size=round(46 * k), label_margin=round(48 * unit), title_margin=round(200 * unit),
        voice_margin=round(height * altura / 100),
    )]

    title_from = 0.0
    if fx["hook"]:
        hook_end = min(fx["hook_segundos"], duration)
        hook_text = fx["hook_texto"] or title
        if hook_text:
            lines.append(f"Dialogue: 2,{_ts(0)},{_ts(hook_end)},Hook,,0,0,0,,"
                         f"{{\\fad(120,120)}}{_escape(hook_text.upper())}")
        title_from = hook_end  # o título entra quando a cor volta
    if title and title_from < duration:
        lines.append(
            f"Dialogue: 1,{_ts(title_from)},{_ts(duration)},Title,,0,0,0,,"
            f"{{\\fad(150,0)\\t(0,150,\\fscx115\\fscy115)\\t(150,300,\\fscx100\\fscy100)}}{_escape(title)}"
        )
    if label:
        lines.append(f"Dialogue: 1,{_ts(0)},{_ts(duration)},Label,,0,0,0,,{{\\fad(200,200)}}{_escape(label)}")

    for block in blocks:
        start, end, text = block[0], min(block[1], duration), block[2]
        if end <= start or start >= duration or not text.strip():
            continue
        if fx["legenda"] == "palavra":
            body = _word_by_word(start, block_words(block), accent if fx["destaque"] else None)
        else:
            body = _escape(text)
        lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Voice,,0,0,0,,{body}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _word_by_word(block_start: float, words: list, accent: str | None) -> str:
    parts = []
    for ws, we, word in words:
        a = max(0, round((ws - block_start) * 1000))
        tags = f"\\alpha&HFF&\\blur6\\t({a},{a + _WORD_FADE_MS},\\alpha&H00&\\blur0)"
        if accent:
            b = max(a + 1, round((we - block_start) * 1000))
            tags += f"\\1c&HFFFFFF&\\t({a},{a + 1},\\1c{accent})\\t({b},{b + 1},\\1c&HFFFFFF&)"
        parts.append(f"{{{tags}}}{_escape(word.upper())}")
    return " ".join(parts)


def build_srt(path: Path, blocks: list) -> None:
    """A fala em .srt, para abrir o corte num editor (CapCut etc.) e ajustar a legenda."""
    def ts(seconds: float) -> str:
        ms = max(0, round(seconds * 1000))
        h, ms = divmod(ms, 3_600_000)
        m, ms = divmod(ms, 60_000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    cues = [f"{i}\n{ts(b[0])} --> {ts(b[1])}\n{b[2]}\n" for i, b in enumerate(blocks, 1)]
    path.write_text("\n".join(cues), encoding="utf-8")


def read_srt(path: Path) -> list[tuple[float, float, str]]:
    """Blocos de um .srt (cortes feitos antes de o cortes.json guardar a legenda)."""
    def secs(ts: str) -> float:
        h, m, rest = ts.strip().split(":")
        s, ms = rest.split(",")
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000

    blocks = []
    for cue in path.read_text(encoding="utf-8").strip().split("\n\n"):
        lines = cue.strip().splitlines()
        if len(lines) >= 3 and "-->" in lines[1]:
            start, end = lines[1].split("-->")
            blocks.append((secs(start), secs(end), " ".join(lines[2:])))
    return blocks
