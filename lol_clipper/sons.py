"""Efeitos sonoros do destaque, sintetizados aqui mesmo (nada baixado, sem direito autoral).

    impacto: grave que cai de tom + estalo curto, para o instante do lance
    whoosh:  ruído que varre do grave ao agudo, para a entrada da câmera lenta

Os .wav são gerados na primeira vez em lol_clipper/assets/sons/.
"""

import math
import random
import wave
from pathlib import Path

import numpy as np

FOLDER = Path(__file__).resolve().parent / "assets" / "sons"
RATE = 48000


def path(name: str) -> Path:
    file = FOLDER / f"{name}.wav"
    if not file.exists():
        FOLDER.mkdir(parents=True, exist_ok=True)
        _write(file, {"impacto": _impact, "whoosh": _whoosh}[name]())
    return file


def _write(file: Path, mono: np.ndarray) -> None:
    mono = mono / max(1e-9, float(np.max(np.abs(mono)))) * 0.89
    stereo = np.repeat((mono * 32767).astype(np.int16)[:, None], 2, axis=1)
    with wave.open(str(file), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(stereo.tobytes())


def _impact() -> np.ndarray:
    n = int(RATE * 0.75)
    t = np.arange(n) / RATE
    # Grave: seno de 110 Hz caindo para 42 Hz, com decaimento rápido.
    freq = 42 + 68 * np.exp(-t * 9)
    phase = 2 * math.pi * np.cumsum(freq) / RATE
    body = np.sin(phase) * np.exp(-t * 5.5)
    body = np.tanh(body * 2.2)  # um pouco de saturação, para "bater" em caixa pequena de celular
    # Estalo: ruído de 25 ms, só os agudos (diferença entre amostras).
    rng = np.random.default_rng(7)
    noise = rng.standard_normal(n)
    click = np.diff(noise, prepend=0) * np.exp(-t * 160) * 0.55
    return body + click


def _whoosh() -> np.ndarray:
    n = int(RATE * 0.5)
    rng = random.Random(11)
    out = np.zeros(n)
    low = band = 0.0
    for i in range(n):
        x = i / n
        center = 250 * (14 ** x)                      # 250 Hz -> 3,5 kHz
        f = 2 * math.sin(math.pi * center / RATE)     # filtro de estado variável (passa-faixa)
        q = 0.35
        inp = rng.uniform(-1, 1)
        high = inp - low - q * band
        band += f * high
        low += f * band
        env = (x / 0.8) ** 2 if x < 0.8 else max(0.0, 1 - (x - 0.8) / 0.2)
        out[i] = band * env
    return out
