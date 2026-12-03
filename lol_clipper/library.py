"""Biblioteca de cortes: lê e altera os cortes.json, gera miniaturas e prévias para o painel."""

import hashlib
import json
import re
import subprocess
from pathlib import Path

from . import effects, video
from .config import output_dir
from .subtitles import read_srt

_LAYOUT_SUFFIX = re.compile(r"_(zoom|crop|blur)$")
_RESULTS = {"Vitoria", "Derrota", "Todos"}
_probe_cache: dict[tuple[str, float], dict] = {}


def cortes_dir(cfg: dict) -> Path:
    return output_dir(cfg) / "cortes"


def cache_dir(cfg: dict, kind: str) -> Path:
    path = output_dir(cfg) / ".cache" / kind
    path.mkdir(parents=True, exist_ok=True)
    return path


def probe(path: Path) -> dict:
    """ffprobe com cache (a lista de gravações é pedida a cada visita)."""
    key = (str(path), path.stat().st_mtime)
    if key not in _probe_cache:
        _probe_cache[key] = video.probe(path)
    return _probe_cache[key]


# --- Leitura -------------------------------------------------------------------------------

def _load(folder: Path) -> dict | None:
    file = folder / "cortes.json"
    if not file.exists():
        return None
    data = json.loads(file.read_text(encoding="utf-8"))
    if isinstance(data, list):  # formato antigo: só a lista
        data = {"cortes": data}
    return data


def _save(folder: Path, data: dict) -> None:
    tmp = folder / "cortes.json.tmp"
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(folder / "cortes.json")


def _folder_info(folder: Path, meta: dict) -> dict:
    """Data, campeão e resultado: do cortes.json ou, nos antigos, do nome da pasta."""
    name = re.sub(r"_\d+$", "", folder.name)  # pasta _2, _3 de outro vídeo da mesma partida
    parts = name.split("_")
    result = meta.get("resultado") or (parts[-1] if parts[-1] in _RESULTS else None)
    champion = meta.get("campeao") or (parts[-2] if len(parts) >= 4 and result != "Todos" else None)
    date = meta.get("inicio_partida") or (f"{parts[0]}T{parts[1][:2]}:{parts[1][2:]}" if len(parts) > 1 else None)
    return {"campeao": champion, "resultado": result, "data": date}


def _base_name(entry: dict) -> str:
    if entry.get("nome"):
        return entry["nome"]
    first = entry.get("files") or ["corte.mp4"]
    return _LAYOUT_SUFFIX.sub("", Path(first[0]).stem)


def _blocks(folder: Path, entry: dict) -> list:
    if "legenda" in entry:
        return entry["legenda"]
    if entry.get("srt") and (folder / entry["srt"]).exists():
        return [list(b) for b in read_srt(folder / entry["srt"])]
    return []


def _layout(entry: dict, files: list[str]) -> str:
    if entry.get("layout"):
        return entry["layout"]
    m = _LAYOUT_SUFFIX.search(Path(files[0]).stem) if files else None
    return m.group(1) if m else "zoom"


def _offset(entry: dict) -> float:
    if "offset" in entry:
        return entry["offset"]
    # Cortes antigos: o fim raramente é cortado pela duração do vídeo; o início pode ter sido (0).
    return entry["video_time"][1] - entry["game_time"][1]


def _effects(cfg: dict, entry: dict, head: dict | None, offset: float) -> dict:
    # Cortes feitos antes dos efeitos: o arquivo saiu com o visual antigo, então é isso que o editor mostra.
    base = effects.from_config(cfg) if "efeitos" in entry else effects.LEGACY
    fx = effects.normalize(entry.get("efeitos"), base)
    if fx["zoom_em"] is None and head:
        fx["zoom_em"] = head["time"] + offset
    return fx


def _view(cfg: dict, folder: Path, index: int, entry: dict, meta: dict) -> dict:
    files = [f for f in entry.get("files", []) if (folder / f).exists()]
    start, end = entry["video_time"]
    offset = _offset(entry)
    head = max(reversed(entry["moments"]), key=lambda m: m["score"]) if entry["moments"] else None
    mtime = max(((folder / f).stat().st_mtime for f in files), default=0)
    return {
        "id": f"{folder.name}/{index}",
        "pasta": folder.name,
        "indice": index,
        "nome": _base_name(entry),
        "label": entry["label"],
        "titulo": entry.get("titulo", entry["label"]),
        "nota": entry["score"],
        "arquivos": files,
        "layout": _layout(entry, files),
        "inicio": start,
        "fim": end,
        # Cortes do Estúdio podem ter trechos acelerados/lentos: duração e lance são do arquivo final.
        "duracao": entry.get("duracao_final", end - start),
        "offset": offset,
        "lance_no_corte": entry.get("lance_saida", (head["time"] + offset - start) if head else (end - start) / 2),
        "formato": entry.get("formato", "vertical"),
        "modo": entry.get("modo"),
        "preset": entry.get("preset"),
        "estudio": meta.get("estudio"),
        "momentos": [{**m, "video": m["time"] + offset} for m in entry["moments"]],
        "legenda": _blocks(folder, entry),
        "legenda_gravada": entry.get("legenda_gravada", True),
        "efeitos": _effects(cfg, entry, head, offset),
        "post": entry.get("post"),
        "editado": entry.get("editado", False),
        "manual": entry.get("manual", False),
        "versao": int(mtime),
        "partida": meta.get("partida"),
        "foco": meta.get("foco"),
        "video": meta.get("video"),
        **_folder_info(folder, meta),
    }


def list_clips(cfg: dict) -> list[dict]:
    root = cortes_dir(cfg)
    if not root.is_dir():
        return []
    clips = []
    for folder in root.iterdir():
        meta = _load(folder) if folder.is_dir() else None
        if meta:
            clips += [_view(cfg, folder, i, e, meta) for i, e in enumerate(meta["cortes"]) if e.get("files")]
    return sorted(clips, key=lambda c: (c["data"] or "", c["indice"]), reverse=True)


def get_clip(cfg: dict, folder_name: str, index: int) -> dict:
    folder = _safe_folder(cfg, folder_name)
    meta = _load(folder)
    if not meta or not 0 <= index < len(meta["cortes"]):
        raise KeyError("corte não encontrado")
    view = _view(cfg, folder, index, meta["cortes"][index], meta)
    src = Path(meta.get("video") or "")
    info = probe(src) if src.is_file() else None
    view["video_existe"] = info is not None
    view["video_duracao"] = info["duration"] if info else None
    view["tem_microfone"] = bool(info) and 1 <= cfg["subtitles"]["mic_track"] <= info["audio_tracks"]
    return view


def _safe_folder(cfg: dict, folder_name: str) -> Path:
    root = cortes_dir(cfg).resolve()
    folder = (root / folder_name).resolve()
    if folder.parent != root or not folder.is_dir():
        raise KeyError("pasta inválida")
    return folder


def clip_file(cfg: dict, folder_name: str, file_name: str) -> Path:
    folder = _safe_folder(cfg, folder_name)
    path = (folder / file_name).resolve()
    if path.parent != folder or not path.is_file():
        raise KeyError("arquivo não encontrado")
    return path


# --- Miniaturas ------------------------------------------------------------------------------

def thumbnail(cfg: dict, folder_name: str, index: int) -> Path:
    clip = get_clip(cfg, folder_name, index)
    if not clip["arquivos"]:
        raise KeyError("corte sem vídeo")
    src = clip_file(cfg, folder_name, clip["arquivos"][0])
    out = cache_dir(cfg, "miniaturas") / f"{_hash(str(src))}_{clip['versao']}.jpg"
    if not out.exists():
        t = min(max(clip["lance_no_corte"], 0.0), max(clip["duracao"] - 0.2, 0.0))
        subprocess.run([video._tool("ffmpeg"), "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(src),
                        "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "4", str(out)], check=True)
    return out


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


# --- Post e exclusão -----------------------------------------------------------------------

def write_post(cfg: dict, folder_name: str, index: int) -> dict:
    """Gera (ou refaz) o post do corte e guarda no cortes.json."""
    from .post import write
    folder = _safe_folder(cfg, folder_name)
    meta = _load(folder)
    entry = meta["cortes"][index]
    print(f"  Escrevendo o post de {entry.get('titulo') or entry['label']}...")
    info = _folder_info(folder, meta)  # cortes antigos: campeão e resultado só no nome da pasta
    entry["post"] = write(cfg, {**meta, "campeao": info["campeao"], "resultado": info["resultado"]}, entry)
    _save(folder, meta)
    print(f"  Post pronto ({entry['post']['feito_por']}).")
    return get_clip(cfg, folder_name, index)


def delete_clip(cfg: dict, folder_name: str, index: int) -> None:
    folder = _safe_folder(cfg, folder_name)
    meta = _load(folder)
    entry = meta["cortes"].pop(index)
    for name in [*entry.get("files", []), entry.get("srt")]:
        if name:
            (folder / name).unlink(missing_ok=True)
    if meta["cortes"]:
        _save(folder, meta)
    else:
        (folder / "cortes.json").unlink(missing_ok=True)
        if not any(folder.iterdir()):
            folder.rmdir()


