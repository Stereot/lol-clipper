"""Estilos de edição do Estúdio. Um preset diz como um trecho vira vídeo: formato, ritmo
(acelerar o que é parado, câmera lenta no lance), destaque do lance, câmera, legenda e áudio.

Cada trecho guarda o id do preset e só os ajustes que o usuário mudou; `resolve` junta os dois.
Presets do usuário ficam em <output_dir>/presets/<id>.json.
"""

import json
import re
import unicodedata
from copy import deepcopy
from pathlib import Path

from .config import output_dir

# Todos os campos de um preset, com o valor neutro (= corte sem edição nenhuma).
BASE = {
    "nome": "",
    "descricao": "",
    "formato": "vertical",          # vertical (1080x1920) | original (resolução da gravação)
    "layout": "zoom",               # só no vertical: zoom | crop | blur
    "ritmo": {
        "parado": 1.0,              # velocidade longe dos lances
        "corte_vazio": 0,           # pula trechos parados (e silenciosos) mais longos que N s; 0 = não
        "camera_lenta": 1.0,        # velocidade no instante do lance (< 1 = câmera lenta)
        "antes": 0.4,               # janela da câmera lenta em volta do lance (s)
        "depois": 0.8,
    },
    "destaque": {
        "zoom": "nenhum",           # nenhum | punch (rápido) | suave
        "flash": False,
        "tremor": False,
        "som": False,               # som de impacto (e whoosh antes da câmera lenta)
        "intensidade": 1.0,
    },
    "camera": {
        "seguir": False,            # enquadramento acompanha a luta (barras de vida na tela)
        "suavidade": 0.5,           # 0 = segue rápido, 1 = bem suave
    },
    "legenda": {
        "titulo": True,             # rótulo do lance no topo
        "fala": True,               # sua fala (só com a faixa do microfone)
        "modo": "blocos",           # blocos | palavra
        "destaque": False,          # pinta a palavra falada
        "fonte": "Montserrat",
        "cor": "#FFD700",
        "tamanho": 1.0,
        "altura": 24,               # % da altura, a partir de baixo
        "rotulo": False,            # rótulo pequeno no canto (compilado)
    },
    "audio": {
        "jogo": 1.0,                # volume do áudio da gravação
        "musica": "",               # "" = sem música; "auto" = uma da pasta de músicas; ou o nome do arquivo
        "musica_vol": 0.25,
        "abaixar_na_fala": True,    # música abaixa quando você fala (precisa da faixa do mic)
    },
    "transicao": {
        "fade_entrada": 0.0,
        "fade_saida": 0.0,
        "entre": 0.3,               # compilado: transição entre trechos (s)
    },
}

BUILTIN = {
    "hype": {
        "nome": "Hype",
        "descricao": "Rápido: acelera o que é parado, câmera lenta + zoom + flash no lance, legenda palavra a palavra.",
        "layout": "zoom",
        "ritmo": {"parado": 1.75, "corte_vazio": 4, "camera_lenta": 0.5, "antes": 0.4, "depois": 0.8},
        "destaque": {"zoom": "punch", "flash": True, "tremor": True, "som": True, "intensidade": 1.0},
        "camera": {"seguir": True, "suavidade": 0.35},
        "legenda": {"modo": "palavra", "destaque": True, "tamanho": 1.1},
        "audio": {"musica": "auto", "musica_vol": 0.3},
    },
    "limpo": {
        "nome": "Limpo",
        "descricao": "Sem efeitos: o trecho no layout, título discreto e a legenda da fala. Bom para levar ao CapCut.",
        "layout": "zoom",
        "legenda": {"modo": "blocos", "tamanho": 0.85},
    },
    "cinematico": {
        "nome": "Cinemático",
        "descricao": "Jogo inteiro com fundo desfocado, câmera lenta suave no lance, fades, música baixa.",
        "layout": "blur",
        "ritmo": {"parado": 1.25, "camera_lenta": 0.6, "antes": 0.6, "depois": 1.2},
        "destaque": {"zoom": "suave", "intensidade": 0.7},
        "camera": {"seguir": True, "suavidade": 0.85},
        "legenda": {"fonte": "Bebas Neue", "cor": "#FFFFFF", "tamanho": 0.8},
        "audio": {"musica": "auto", "musica_vol": 0.18},
        "transicao": {"fade_entrada": 0.4, "fade_saida": 0.6},
    },
    "compilado": {
        "nome": "Compilado 16:9",
        "descricao": "Resolução original para YouTube/Twitter: acelera o parado, flash leve, rótulo da play no canto.",
        "formato": "original",
        "ritmo": {"parado": 1.5, "camera_lenta": 0.6, "antes": 0.3, "depois": 0.6},
        "destaque": {"flash": True, "intensidade": 0.5},
        "legenda": {"titulo": False, "rotulo": True, "tamanho": 0.9},
        "transicao": {"entre": 0.3},
    },
}
DEFAULT = "limpo"

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_CHOICES = {
    ("formato",): ("vertical", "original"),
    ("layout",): ("zoom", "crop", "blur"),
    ("destaque", "zoom"): ("nenhum", "punch", "suave"),
    ("legenda", "modo"): ("blocos", "palavra"),
}
_RANGES = {
    ("ritmo", "parado"): (1.0, 3.0), ("ritmo", "corte_vazio"): (0, 30), ("ritmo", "camera_lenta"): (0.25, 1.0),
    ("ritmo", "antes"): (0.0, 3.0), ("ritmo", "depois"): (0.0, 4.0),
    ("destaque", "intensidade"): (0.2, 1.5), ("camera", "suavidade"): (0.0, 1.0),
    ("legenda", "tamanho"): (0.5, 1.8), ("legenda", "altura"): (5, 60),
    ("audio", "jogo"): (0.0, 2.0), ("audio", "musica_vol"): (0.0, 1.0),
    ("transicao", "fade_entrada"): (0.0, 3.0), ("transicao", "fade_saida"): (0.0, 3.0),
    ("transicao", "entre"): (0.0, 1.5),
}


def _merge(base: dict, over: dict | None) -> dict:
    out = deepcopy(base)
    for key, value in (over or {}).items():
        if key not in out:
            continue
        if isinstance(out[key], dict):
            if isinstance(value, dict):
                out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def _clean(p: dict) -> dict:
    """Valida tipos e limites (o que vem do navegador pode ser qualquer coisa)."""
    from .effects import FONTS

    def walk(node: dict, ref: dict, path: tuple):
        for key, default in ref.items():
            here = path + (key,)
            value = node.get(key, default)
            if isinstance(default, dict):
                walk(node.setdefault(key, {}), default, here)
                continue
            if here in _CHOICES:
                node[key] = value if value in _CHOICES[here] else default
            elif isinstance(default, bool):
                node[key] = bool(value)
            elif isinstance(default, (int, float)):
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    value = default
                lo, hi = _RANGES.get(here, (-1e9, 1e9))
                node[key] = min(hi, max(lo, value))
            else:
                node[key] = str(value if value is not None else default)[:200]
    out = deepcopy(p)
    walk(out, BASE, ())
    leg = out["legenda"]
    if leg["fonte"] not in FONTS:
        leg["fonte"] = BASE["legenda"]["fonte"]
    if not _HEX.match(leg["cor"]):
        leg["cor"] = BASE["legenda"]["cor"]
    leg["cor"] = leg["cor"].upper()
    return out


def _user_dir(cfg: dict) -> Path:
    return output_dir(cfg) / "presets"


def _user_presets(cfg: dict) -> dict[str, dict]:
    folder = _user_dir(cfg)
    found = {}
    if folder.is_dir():
        for file in sorted(folder.glob("*.json")):
            try:
                found[file.stem] = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
    return found


def all_presets(cfg: dict) -> dict[str, dict]:
    """id -> preset completo (embutidos primeiro, depois os do usuário)."""
    out = {pid: _clean(_merge(BASE, p)) for pid, p in BUILTIN.items()}
    for pid, p in _user_presets(cfg).items():
        out[pid] = {**_clean(_merge(BASE, p)), "usuario": True}
    return out


def resolve(cfg: dict, preset_id: str | None, ajustes: dict | None = None) -> dict:
    presets = all_presets(cfg)
    base = presets.get(preset_id or "") or presets[DEFAULT]
    base = {k: v for k, v in base.items() if k != "usuario"}
    return _clean(_merge(base, ajustes))


def save_user(cfg: dict, name: str, preset: dict) -> str:
    slug = unicodedata.normalize("NFKD", name.lower()).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "_", slug).strip("_")[:40] or "meu_preset"
    if slug in BUILTIN:
        slug += "_meu"
    data = _clean(_merge(BASE, {**preset, "nome": name.strip()[:40] or "Meu preset"}))
    data["descricao"] = data["descricao"] or "Salvo por você."
    folder = _user_dir(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{slug}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return slug


def delete_user(cfg: dict, preset_id: str) -> None:
    if preset_id in BUILTIN or not re.fullmatch(r"[a-z0-9_]+", preset_id):
        raise KeyError("só dá para apagar presets seus")
    (_user_dir(cfg) / f"{preset_id}.json").unlink(missing_ok=True)
