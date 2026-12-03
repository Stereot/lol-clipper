"""Efeitos opcionais de cada corte: legenda palavra a palavra, estilo da legenda,
zoom de impacto no lance e hook em preto e branco no começo.

Os padrões vêm de [efeitos] no config; cada corte guarda os seus no cortes.json e o
editor do painel muda corte a corte.
"""

import re
import shutil
from pathlib import Path

FONTS_DIR = Path(__file__).resolve().parent / "assets" / "fonts"

# nome na interface -> (nome da família dentro do arquivo, arquivo em assets/fonts, negrito ASS,
#                       em / tamanho ASS = unitsPerEm / (usWinAscent + usWinDescent), lido de cada arquivo)
FONTS = {
    "Arial Black": ("Arial Black", None, True, 0.7091),
    "Montserrat": ("Montserrat Thin Black", "Montserrat-Black.ttf", False, 0.6402),
    "Anton": ("Anton", "Anton-Regular.ttf", False, 0.5769),
    "Bebas Neue": ("Bebas Neue", "BebasNeue-Regular.ttf", False, 0.7692),
    "Poppins": ("Poppins Black", "Poppins-Black.ttf", False, 0.5675),
}


def size_scale(font: str) -> float:
    """O libass encaixa a altura total da fonte no tamanho ASS, então fontes altas saem menores.
    Este fator deixa todas com o mesmo "em" da Arial Black: trocar a fonte não encolhe o texto."""
    return FONTS["Arial Black"][3] / FONTS[font][3]

DEFAULTS = {
    "legenda": "palavra",   # "blocos" (3 palavras de uma vez) ou "palavra" (cada uma quando é falada)
    "destaque": True,       # pinta a palavra que está sendo falada com a cor de destaque
    "fonte": "Montserrat",
    "cor": "#FFD700",       # título e destaque
    "altura": 24,           # legenda da fala: % da altura, a partir de baixo
    "tamanho": 1.0,         # multiplicador das letras
    "zoom": True,           # zoom + flash no instante do lance principal
    "zoom_em": None,        # segundo do vídeo original (None = lance principal)
    "hook": False,          # primeiros segundos em P&B com uma frase
    "hook_texto": "",       # vazio = usa o título
    "hook_segundos": 1.5,
}

# Visual dos cortes feitos antes dos efeitos existirem (o que está gravado nesses arquivos).
LEGACY = {**DEFAULTS, "legenda": "blocos", "destaque": False, "fonte": "Arial Black", "zoom": False, "hook": False}

ZOOM_AMOUNT = 0.16
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def from_config(cfg: dict) -> dict:
    return normalize(cfg.get("efeitos"), DEFAULTS)


def normalize(raw: dict | None, base: dict) -> dict:
    """Junta as opções salvas com os padrões, descartando valores inválidos."""
    out = dict(base)
    for key, value in (raw or {}).items():
        if key not in DEFAULTS:
            continue
        if key == "legenda" and value in ("blocos", "palavra"):
            out[key] = value
        elif key == "fonte" and value in FONTS:
            out[key] = value
        elif key == "cor" and isinstance(value, str) and _HEX.match(value):
            out[key] = value.upper()
        elif key in ("destaque", "zoom", "hook"):
            out[key] = bool(value)
        elif key == "altura" and isinstance(value, (int, float)):
            out[key] = max(5.0, min(60.0, float(value)))
        elif key == "tamanho" and isinstance(value, (int, float)):
            out[key] = max(0.6, min(1.8, float(value)))
        elif key == "hook_segundos" and isinstance(value, (int, float)):
            out[key] = max(0.5, min(5.0, float(value)))
        elif key == "zoom_em":
            out[key] = float(value) if isinstance(value, (int, float)) else None
        elif key == "hook_texto":
            out[key] = str(value or "")[:60]
    return out


def ass_color(hex_color: str, alpha: int = 0) -> str:
    """#RRGGBB -> &HAABBGGRR& (ordem do ASS)."""
    r, g, b = hex_color[1:3], hex_color[3:5], hex_color[5:7]
    return f"&H{alpha:02X}{b}{g}{r}&".upper()


def copy_font(efeitos: dict, folder: Path) -> bool:
    """Põe o arquivo da fonte na pasta da legenda (o ffmpeg roda nela). True se copiou."""
    _, file, _, _ = FONTS[efeitos["fonte"]]
    if not file or not (FONTS_DIR / file).exists():
        return False
    shutil.copy(FONTS_DIR / file, folder / file)
    return True


def video_filters(efeitos: dict, impact_at: float | None) -> list[str]:
    """Filtros aplicados ao quadro vertical já montado (1080x1920), antes da legenda."""
    filters = []
    if efeitos["zoom"] and impact_at is not None and impact_at >= 0:
        t0 = f"{impact_at:.3f}"
        # sobe em 0,12 s e volta em 0,5 s (envelope sem degrau)
        env = f"clip((t-{t0})/0.12,0,1)*(1-clip((t-{t0}-0.12)/0.5,0,1))"
        z = f"(1+{ZOOM_AMOUNT}*{env})"
        filters.append(f"scale=w='trunc(1080*{z}/2)*2':h='trunc(1920*{z}/2)*2':eval=frame")
        filters.append("crop=1080:1920")
        filters += _flash(impact_at, 0.85)
    if efeitos["hook"]:
        h = f"{efeitos['hook_segundos']:.3f}"
        filters.append(f"hue=s=0:enable='lt(t,{h})'")
        filters.append(f"noise=alls=16:allf=t+u:enable='lt(t,{h})'")
        filters.append(f"vignette=angle=PI/4:enable='lt(t,{h})'")
        filters += _flash(efeitos["hook_segundos"], 0.6)
    return filters


def _flash(at: float, strength: float) -> list[str]:
    a, b, c = at, at + 0.05, at + 0.11
    return [
        f"drawbox=x=0:y=0:w=iw:h=ih:color=white@{strength:.2f}:t=fill:enable='between(t,{a:.3f},{b:.3f})'",
        f"drawbox=x=0:y=0:w=iw:h=ih:color=white@{strength / 2:.2f}:t=fill:enable='between(t,{b:.3f},{c:.3f})'",
    ]
