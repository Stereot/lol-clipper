"""Alinha o vídeo com o relógio do jogo.

O cronômetro do HUD é lido com o OCR do Windows em vários pontos do vídeo. Isso funciona
igual para a gravação da sua partida, para o modo espectador (que mostra o jogo com ~3 min
de atraso) e para replays, sem depender do horário do arquivo.
"""

import asyncio
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .video import _tool

# Faixa do topo da tela onde fica o relógio, do centro (espectador/replay) até o canto
# direito (HUD do jogador), em fração da largura/altura.
_LEFT, _HEIGHT = 0.39, 0.105
_CLOCK = re.compile(r"^(\d{1,3})[:.](\d{2})$")
# Nome que o OBS ("2026-10-02 20-15-33") e o NVIDIA App ("2026.10.02 - 20.15.33") dão.
_NAME_TIME = re.compile(r"(\d{4})[-.](\d{2})[-.](\d{2})(?: - |[ _])(\d{2})[-.](\d{2})[-.](\d{2})")


@dataclass
class Reading:
    video: float  # segundo do vídeo
    game: float   # relógio do jogo naquele frame (s)

    @property
    def offset(self) -> float:
        return self.video - self.game


def recording_start(video: Path, duration: float) -> float:
    """Epoch do início da gravação: pelo nome do arquivo ou, se não der, pela data de modificação."""
    m = _NAME_TIME.search(video.stem)
    if m:
        try:
            return datetime(*map(int, m.groups())).timestamp()
        except ValueError:
            pass
    return video.stat().st_mtime - duration


def parse_manual(text: str) -> Reading:
    """'1:05=26:05' -> no segundo 65 do vídeo o relógio do jogo marcava 26:05."""
    def secs(part: str) -> float:
        value = 0.0
        for piece in part.strip().split(":"):
            value = value * 60 + float(piece)
        return value

    video_part, sep, game_part = text.partition("=")
    if not sep:
        raise ValueError('use o formato VIDEO=JOGO, por exemplo "1:05=26:05"')
    return Reading(secs(video_part), secs(game_part) + 0.5)


def _ocr_engine():
    # O pacote winrt traz um msvcp140.dll antigo. Se ele carregar primeiro, importar o
    # onnxruntime depois (o Whisper usa para achar a voz) derruba o processo sem mensagem.
    # Carregando o onnxruntime antes, vale o msvcp140.dll novo do sistema, que serve aos dois.
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        pass
    try:
        from winrt.windows.media.ocr import OcrEngine
    except ImportError:
        return None
    return OcrEngine.try_create_from_user_profile_languages()


def _grab(video: Path, t: float, box: tuple[int, int, int, int], scale: int) -> bytes:
    x, y, w, h = box
    vf = f"crop={w}:{h}:{x}:{y},scale={w * scale}:{h * scale}:flags=lanczos,format=bgra"
    cmd = [_tool("ffmpeg"), "-v", "error", "-ss", f"{t:.3f}", "-i", str(video),
           "-frames:v", "1", "-vf", vf, "-f", "rawvideo", "pipe:1"]
    return subprocess.run(cmd, capture_output=True).stdout


async def _recognize(engine, data: bytes, w: int, h: int) -> list[str]:
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter

    writer = DataWriter()
    writer.write_bytes(data)
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, w, h)
    result = await engine.recognize_async(bitmap)
    return [word.text for line in result.lines for word in line.words]


def clock_readings(video: Path, duration: float, width: int, height: int,
                   quick: bool = True) -> tuple[list[Reading], float]:
    """Lê o relógio do jogo ao longo do vídeo. Retorna as leituras confiáveis e o intervalo usado.

    quick: primeiro ~12 leituras espalhadas. Numa gravação da própria partida o relógio anda
    junto com o vídeo, então todas dão o mesmo deslocamento e isso basta. Se discordarem
    (replay com pausas, espectador, duas partidas no arquivo), faz a leitura densa."""
    engine = _ocr_engine()
    if engine is None:
        print("  ! OCR do Windows indisponível; não dá para ler o relógio do jogo.")
        return [], 0.0

    w, h = int(width * (1 - _LEFT)), int(height * _HEIGHT)
    box = (width - w, 0, w, h)
    scale = max(1, round(3 * 1080 / height))  # o texto do HUD é pequeno: amplia antes do OCR

    def read(times: list[float]) -> list[Reading]:
        async def run() -> list[Reading]:
            found = []
            with ThreadPoolExecutor(4) as pool:
                for i in range(0, len(times), 8):  # em lotes, para não segurar muitos frames na memória
                    batch = times[i:i + 8]
                    for t, data in zip(batch, pool.map(lambda t: _grab(video, t, box, scale), batch)):
                        if len(data) != w * scale * h * scale * 4:
                            continue
                        for text in await _recognize(engine, data, w * scale, h * scale):
                            m = _CLOCK.match(text)
                            if m and int(m[2]) < 60:
                                found.append(Reading(t, int(m[1]) * 60 + int(m[2]) + 0.5))
            return found
        return asyncio.run(run())

    if quick and duration > 120:
        n = 12
        step = duration / n
        found = read([step / 2 + i * step for i in range(n)])
        if len(found) >= 4:
            offsets = sorted(r.offset for r in found)
            median = offsets[len(offsets) // 2]
            agree = [r for r in found if abs(r.offset - median) <= 1.5]
            # Conta por instante, não por leitura: num mesmo quadro o OCR também lê os
            # cronômetros de objetivo (dragão, barão), que não batem e são só ruído.
            seen = {r.video for r in found}
            good = {r.video for r in agree}
            if len(good) >= len(seen) - 1 and len(good) >= 4:
                return agree, step
        print("  O relógio não anda junto com o vídeo (pausa, replay ou espectador); lendo mais pontos...")

    step = min(20.0, max(3.0, duration / 10))
    times = [step / 2 + i * step for i in range(int((duration - 0.5 - step / 2) // step) + 1)]
    return _consistent(read(times), step), step


def screen_text(video: Path, times: list[float], width: int, height: int) -> str:
    """Todo o texto legível nesses frames, só letras e números, em minúsculas. No HUD de
    espectador/replay aparecem os nomes dos 10 jogadores nas laterais."""
    engine = _ocr_engine()
    if engine is None:
        return ""
    scale = max(1, round(2 * 1080 / height))

    async def run() -> list[str]:
        words = []
        for t in times:
            data = _grab(video, t, (0, 0, width, height), scale)
            if len(data) == width * scale * height * scale * 4:
                words += await _recognize(engine, data, width * scale, height * scale)
        return words

    return normalize(" ".join(asyncio.run(run())))


def normalize(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


def _consistent(readings: list[Reading], step: float) -> list[Reading]:
    # Uma leitura só vale se outra leitura próxima concorda com o mesmo deslocamento.
    # Isso descarta erros do OCR e os cronômetros de objetivo (que contam para trás).
    return [r for r in readings
            if any(s is not r and abs(s.video - r.video) <= 3 * step + 1 and abs(s.offset - r.offset) <= 1.5
                   for s in readings)]


class Sync:
    """Converte tempo de jogo em tempo de vídeo pela leitura do relógio mais próxima, o que
    também acompanha pausas e saltos de um replay."""

    def __init__(self, readings: list[Reading], max_gap: float):
        self.readings = readings
        self.max_gap = max_gap

    def video_time(self, game: float) -> float | None:
        nearest = min(self.readings, key=lambda r: abs(r.game - game))
        if abs(nearest.game - game) > self.max_gap:
            return None  # trecho da partida que não está no vídeo
        return game + nearest.offset
