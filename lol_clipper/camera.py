"""Câmera que segue a luta: acha as barras de vida dos campeões na tela e move o
enquadramento vertical para onde eles estão.

As barras de campeão são faixas largas e grossas acima de cada um (vermelho = inimigo,
azul = aliado, verde = você). As de tropa são curtas e finas, e o HUD fica nas bordas,
então dá para separar só com cor + tamanho, sem modelo de IA. Roda em quadros reduzidos
(480x270, 5 por segundo): poucos segundos por trecho.
"""

import subprocess
from pathlib import Path

import numpy as np

from . import video

STEP = 0.2                 # segundos entre amostras
_W, _H = 480, 270
_MIN_RUN = 12              # largura mínima (px a 480) de um pedaço de barra de campeão
_BELOW = 0.07              # o campeão fica um pouco abaixo da barra (fração da altura)


def _hud_mask() -> np.ndarray:
    """True onde pode haver barra de campeão (fora do HUD do jogador e do espectador)."""
    ok = np.ones((_H, _W), dtype=bool)
    ok[: int(_H * 0.06)] = False                      # placar / relógio no topo
    ok[int(_H * 0.88):] = False                       # HUD de baixo (habilidades, vida grande)
    ok[:, : int(_W * 0.06)] = False                   # quadros do time (espectador)
    ok[:, int(_W * 0.94):] = False
    ok[: int(_H * 0.33), : int(_W * 0.14)] = False     # painel de cima à esquerda
    ok[int(_H * 0.55):, int(_W * 0.79):] = False      # retratos do time + minimapa
    ok[int(_H * 0.50): int(_H * 0.74), : int(_W * 0.28)] = False  # caixa do chat (nomes coloridos)
    return ok


_MASK = _hud_mask()


def _runs(mask: np.ndarray) -> np.ndarray:
    """Faixas horizontais finas: pelo menos _MIN_RUN de largura, 2 linhas de altura e no
    máximo 4 (uma mancha grande da mesma cor, como uma estrutura azul, não é barra)."""
    c = np.cumsum(mask, axis=1, dtype=np.int32)
    win = np.zeros_like(mask)
    win[:, _MIN_RUN - 1:] = (c[:, _MIN_RUN - 1:] - np.pad(c, ((0, 0), (1, 0)))[:, : -_MIN_RUN]) == _MIN_RUN
    # coberto na linha r e r+1, livre 3 linhas acima e 4 abaixo
    pad = np.pad(win, ((3, 5), (0, 0)))
    out = pad[3:-5] & pad[4:-4] & ~pad[:-8] & ~pad[8:]
    return out


def bars(frame: np.ndarray) -> tuple[float, float, float]:
    """(cx, cy, peso) do centro da luta num quadro RGB 480x270; peso 0 = nenhum campeão visto."""
    r, g, b = (frame[..., i].astype(np.int16) for i in range(3))
    # Cores medidas em gravações reais (o vídeo comprime e mistura as bordas, então as
    # regras são por diferença entre canais, não por valor exato).
    enemy = (r > 140) & (r - g > 70) & (r - b > 60)
    ally = (b > 120) & (b - r > 70) & (b - g > 25)
    own = (g > 130) & (g - b > 60) & (g - r > 20)
    xs_all, ys_all, ws_all = [], [], []
    # Inimigos e você pesam mais: são o centro da jogada (aliado longe costuma ser outra coisa).
    for mask, weight in ((enemy, 3.0), (ally, 1.0), (own, 3.0)):
        ys, xs = np.nonzero(_runs(mask & _MASK))
        xs_all.append(xs)
        ys_all.append(ys)
        ws_all.append(np.full(xs.size, weight))
    xs, ys, ws = np.concatenate(xs_all), np.concatenate(ys_all), np.concatenate(ws_all)
    if ws.sum() < 3:
        return 0.5, 0.5, 0.0
    # Mediana ponderada: com dois grupos longe um do outro, fica no maior (a média cairia no vazio).
    cx = _wmedian(xs, ws) / _W
    cy = min(1.0, _wmedian(ys, ws) / _H + _BELOW)
    return cx, cy, float(ws.sum())


def _wmedian(values: np.ndarray, weights: np.ndarray) -> float:
    order = np.argsort(values)
    cum = np.cumsum(weights[order])
    return float(values[order][np.searchsorted(cum, cum[-1] / 2)])


def analyze(src: Path, start: float, end: float) -> list[list[float]]:
    """Amostras [tempo da gravação, cx, cy, peso] a cada STEP segundos."""
    cmd = [video._tool("ffmpeg"), "-v", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
           "-i", str(src), "-an", "-sn", "-vf", f"fps={1 / STEP:g},scale={_W}:{_H}",
           "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    data = subprocess.run(cmd, capture_output=True, check=True).stdout
    frames = np.frombuffer(data, dtype=np.uint8)
    n = frames.size // (_W * _H * 3)
    frames = frames[: n * _W * _H * 3].reshape(n, _H, _W, 3)
    return [[round(start + i * STEP, 2), *map(lambda v: round(float(v), 4), bars(f))] for i, f in enumerate(frames)]


def smooth(samples: list[list[float]], softness: float) -> list[list[float]]:
    """Trajetória suave a partir das amostras: segura onde não há campeão, ignora tremidas
    pequenas, limita a velocidade e não se afasta demais do centro (uma barra de torre
    confundida com campeão não leva a câmera para o canto). softness 0 = rápido, 1 = suave."""
    if not samples:
        return []
    follow = 0.55 - 0.45 * softness          # quanto anda em direção ao alvo a cada amostra
    max_step = 0.09 - 0.06 * softness        # fração da tela por amostra (0,2 s)
    dead = 0.02 + 0.04 * softness
    first = next((s for s in samples if s[3] > 0), None)
    x, y = (first[1], first[2]) if first else (0.5, 0.5)
    out = []
    for t, cx, cy, w in samples:
        if w > 0:
            for axis, target in ((0, cx), (1, cy)):
                pos = x if axis == 0 else y
                delta = target - pos
                if abs(delta) > dead:
                    move = max(-max_step, min(max_step, delta * follow))
                    if axis == 0:
                        x += move
                    else:
                        y += move
        x = min(0.72, max(0.28, x))
        y = min(0.70, max(0.30, y))
        out.append([t, round(x, 4), round(y, 4)])
    return out
