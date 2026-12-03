"""Corte, enquadramento vertical e legenda via ffmpeg."""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np

W, H = 1080, 1920

# Fundo desfocado: reduz antes de desfocar (bem mais rápido) e amplia de volta.
_BLUR_BG = f"scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=8:2,scale={W}:{H}"

LAYOUTS = {
    # Faixa 9:16 do centro, tela cheia.
    "crop": f"[0:v]crop=trunc(ih*9/32)*2:ih,scale={W}:{H},setsar=1[base]",
    # Jogo inteiro (16:9) no meio, fundo desfocado em cima e embaixo.
    "blur": (
        f"[0:v]split[a][b];[a]{_BLUR_BG}[bg];[b]scale={W}:-2[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[base]"
    ),
    # Centro 4:5 ampliado: mostra bem mais da luta que o crop e ainda ocupa ~70% da tela.
    "zoom": (
        f"[0:v]split[a][b];[a]{_BLUR_BG}[bg];[b]crop=trunc(ih*2/5)*2:ih,scale={W}:-2[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[base]"
    ),
}


def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"{name} não encontrado no PATH. Instale com: winget install Gyan.FFmpeg")
    return path


def probe(video: Path) -> dict:
    out = subprocess.run(
        [_tool("ffprobe"), "-v", "error", "-show_entries",
         "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate",
         "-of", "json", str(video)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    ).stdout
    data = json.loads(out)
    streams = data.get("streams", [])
    first_video = next((s for s in streams if s.get("codec_type") == "video"), {})
    first_audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    try:
        num, den = (first_video.get("r_frame_rate") or "30/1").split("/")
        fps = float(num) / float(den)
    except (ValueError, ZeroDivisionError):
        fps = 30.0
    return {
        "duration": float(data["format"]["duration"]),
        "width": int(first_video.get("width", 1920)),
        "height": int(first_video.get("height", 1080)),
        "fps": fps if 1 <= fps <= 240 else 30.0,
        "vcodec": first_video.get("codec_name"),
        "acodec": first_audio.get("codec_name"),
        "audio_tracks": sum(1 for s in streams if s.get("codec_type") == "audio"),
    }


def _encoder_args(vcfg: dict) -> list[str]:
    encoder = vcfg["encoder"]
    if encoder.endswith("_nvenc"):
        return ["-c:v", encoder, "-preset", "p5", "-rc", "vbr", "-cq", str(vcfg["crf"]), "-b:v", "0"]
    return ["-c:v", encoder, "-preset", vcfg["preset"], "-crf", str(vcfg["crf"])]


def render_clip(video: Path, start: float, duration: float, out_path: Path, layout: str,
                vcfg: dict, audio_index: int, ass_path: Path | None = None,
                efeitos: dict | None = None, impact_at: float | None = None) -> None:
    """impact_at: segundo do lance dentro do corte (zoom de impacto)."""
    from . import effects

    chain = effects.video_filters(efeitos, impact_at) if efeitos else []
    if ass_path:
        # O filtro "ass" se confunde com "C:\..." no Windows; rodando o ffmpeg na pasta
        # da legenda dá para referenciar só pelo nome (e a fonte fica nessa mesma pasta).
        has_font = bool(efeitos) and effects.copy_font(efeitos, ass_path.parent)
        chain.append(f"ass={ass_path.name}" + (":fontsdir=." if has_font else ""))
    graph = LAYOUTS[layout] + ";[base]" + (",".join(chain) or "null") + "[v]"

    def run(encoder_args: list[str]) -> subprocess.CompletedProcess:
        cmd = [
            _tool("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{start:.3f}", "-i", str(video.resolve()), "-t", f"{duration:.3f}",
            "-filter_complex", graph,
            "-map", "[v]", "-map", f"0:a:{audio_index}?",
            *encoder_args, "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
            str(out_path.resolve()),
        ]
        cwd = ass_path.parent if ass_path else None
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")

    result = run(_encoder_args(vcfg))
    if result.returncode != 0 and vcfg["encoder"].endswith("_nvenc"):
        # Driver antigo, GPU ocupada, sessões NVENC esgotadas...: refaz na CPU.
        reason = result.stderr.strip().splitlines()[:1] or ["?"]  # a 1ª linha traz a causa
        print(f"  ! NVENC falhou ({reason[0]}). Gerando com libx264 (CPU).")
        result = run(_encoder_args({**vcfg, "encoder": "libx264"}))
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg falhou ao gerar {out_path.name}:\n{result.stderr[-2000:]}")


def extract_audio(video: Path, start: float, duration: float, audio_index: int) -> np.ndarray:
    """Áudio mono 16 kHz em float32, o formato que o Whisper espera."""
    cmd = [
        _tool("ffmpeg"), "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-i", str(video), "-t", f"{duration:.3f}",
        "-map", f"0:a:{audio_index}", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1",
    ]
    result = subprocess.run(cmd, capture_output=True, check=True)
    return np.frombuffer(result.stdout, dtype=np.float32)
