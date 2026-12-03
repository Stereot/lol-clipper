"""Estúdio: um projeto por gravação. Guarda os lances achados, os trechos escolhidos na linha
do tempo e prepara o que o navegador precisa (vídeo que toca no navegador, miniaturas, onda
do áudio). Exporta os trechos com o preset de cada um.

    <output_dir>/projetos/<id>.json        o projeto
    <output_dir>/.cache/estudio/<id>/      proxy.mp4, miniaturas.jpg, midia.json
    <output_dir>/cortes/<pasta>/           vídeos exportados + cortes.json (aparecem em Exportados)
"""

import hashlib
import json
import re
import subprocess
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import Path

import numpy as np

from . import edit, library, presets, video
from .config import output_dir, recordings_dir

VIDEO_EXTS = {".mkv", ".mp4", ".mov", ".flv", ".ts"}
_ONDA_PASSO = 0.25  # segundos por ponto da onda do áudio


# --- Projeto ---------------------------------------------------------------------------------

def project_id(src: Path) -> str:
    return hashlib.sha1(str(src.resolve()).lower().encode("utf-8")).hexdigest()[:12]


def _projects_dir(cfg: dict) -> Path:
    path = output_dir(cfg) / "projetos"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _media_dir(cfg: dict, pid: str) -> Path:
    path = output_dir(cfg) / ".cache" / "estudio" / pid
    path.mkdir(parents=True, exist_ok=True)
    return path


def _file(cfg: dict, pid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", pid):
        raise KeyError("projeto inválido")
    return _projects_dir(cfg) / f"{pid}.json"


def load(cfg: dict, pid: str) -> dict:
    file = _file(cfg, pid)
    if not file.exists():
        raise KeyError("projeto não encontrado")
    return json.loads(file.read_text(encoding="utf-8"))


def save(cfg: dict, project: dict) -> None:
    file = _file(cfg, project["id"])
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(project, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(file)


_locks: dict[str, threading.RLock] = {}


def patch(cfg: dict, pid: str, change) -> dict:
    """Carrega, altera (change(projeto)) e salva sob a trava do projeto: o Estúdio salva os
    trechos enquanto uma busca ou exportação está rodando, e uma não pode apagar a outra."""
    with _locks.setdefault(pid, threading.RLock()):
        p = load(cfg, pid)
        change(p)
        save(cfg, p)
        return p


def open_video(cfg: dict, src: Path) -> dict:
    """Projeto desta gravação (cria na primeira vez)."""
    src = src.resolve()
    if not src.is_file() or src.suffix.lower() not in VIDEO_EXTS:
        raise KeyError("vídeo não encontrado")
    pid = project_id(src)
    try:
        project = load(cfg, pid)
        if project["video"] != str(src):
            project["video"] = str(src)
            save(cfg, project)
        return project
    except KeyError:
        pass
    info = video.probe(src)
    project = {
        "id": pid, "video": str(src), "nome": src.name, "criado": time.time(),
        "duracao": info["duration"], "largura": info["width"], "altura": info["height"],
        "fps": info["fps"], "faixas_audio": info["audio_tracks"],
        "analises": [], "analise": 0,
        "trechos": [], "fala": {"faixas": [], "palavras": []}, "camera": {},
        "exportados": {},
    }
    save(cfg, project)
    return project


def list_projects(cfg: dict) -> list[dict]:
    out = []
    for file in _projects_dir(cfg).glob("*.json"):
        try:
            p = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append(summary(cfg, p))
    return sorted(out, key=lambda p: p["modificado"], reverse=True)


def summary(cfg: dict, p: dict) -> dict:
    a = _analysis(p)
    src = Path(p["video"])
    return {
        "id": p["id"], "nome": p["nome"], "video": p["video"], "existe": src.is_file(),
        "duracao": p["duracao"], "trechos": len(p["trechos"]),
        "lances": len(a["lances"]) if a else None,
        "campeao": a.get("campeao") if a else None, "resultado": a.get("resultado") if a else None,
        "modificado": _file(cfg, p["id"]).stat().st_mtime,
    }


def _analysis(p: dict) -> dict | None:
    if not p["analises"]:
        return None
    return p["analises"][min(p.get("analise", 0), len(p["analises"]) - 1)]


def view(cfg: dict, pid: str) -> dict:
    """Projeto + o que já está pronto de mídia, para o Estúdio."""
    p = load(cfg, pid)
    media = _media_dir(cfg, pid)
    meta_file = media / "midia.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
    info_mic = 1 <= cfg["subtitles"]["mic_track"] <= p["faixas_audio"]
    return {
        **p,
        "existe": Path(p["video"]).is_file(),
        "midia": meta,
        "tem_microfone": info_mic,
        "lances_cfg": {k: cfg["clips"][k] for k in ("pre_seconds", "post_seconds", "merge_gap", "max_duration",
                                                     "min_score")},
        "preset_padrao": cfg.get("estudio", {}).get("preset", presets.DEFAULT),
    }


def update(cfg: dict, pid: str, body: dict) -> dict:
    """O que o Estúdio salva sozinho: trechos e a partida escolhida."""
    def change(p: dict):
        if isinstance(body.get("trechos"), list):
            p["trechos"] = [t for t in (_clean_trecho(x, p["duracao"]) for x in body["trechos"]) if t]
        if isinstance(body.get("analise"), int) and 0 <= body["analise"] < max(1, len(p["analises"])):
            p["analise"] = body["analise"]
    return patch(cfg, pid, change)


def _clean_trecho(t: dict, duration: float) -> dict | None:
    try:
        start = max(0.0, float(t["inicio"]))
        end = min(duration, float(t["fim"]))
    except (KeyError, TypeError, ValueError):
        return None
    if end - start < 0.5:
        return None
    lance = t.get("lance")
    return {
        "id": re.sub(r"[^a-z0-9]", "", str(t.get("id") or ""))[:16] or hashlib.sha1(f"{start}{end}{time.time()}".encode()).hexdigest()[:8],
        "inicio": round(start, 3), "fim": round(end, 3),
        "titulo": str(t.get("titulo") or "")[:60],
        "preset": str(t.get("preset") or presets.DEFAULT)[:40],
        "ajustes": t.get("ajustes") if isinstance(t.get("ajustes"), dict) else {},
        "lance": float(lance) if isinstance(lance, (int, float)) and start <= lance <= end else None,
    }


# --- Preparar a mídia do navegador --------------------------------------------------------------

def prepare(cfg: dict, pid: str) -> dict:
    """Proxy que toca no navegador, miniaturas da linha do tempo e onda do áudio."""
    p = load(cfg, pid)
    src = Path(p["video"])
    if not src.is_file():
        raise RuntimeError("a gravação não está mais no lugar")
    media = _media_dir(cfg, pid)
    meta_file = media / "midia.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
    if meta.get("bytes") != src.stat().st_size:
        meta = {"bytes": src.stat().st_size}
    info = video.probe(src)
    audio = min(cfg["video"]["audio_track"], max(info["audio_tracks"], 1)) - 1

    if not meta.get("proxy"):
        print("[1/3] Preparando o vídeo para tocar no navegador...")
        meta["proxy"] = _make_proxy(src, info, audio, media / "proxy.mp4")
        meta_file.write_text(json.dumps(meta), encoding="utf-8")
    if not meta.get("miniaturas"):
        print("[2/3] Gerando as miniaturas da linha do tempo...")
        meta["miniaturas"] = _make_filmstrip(src, info, media / "miniaturas.jpg")
        meta_file.write_text(json.dumps(meta), encoding="utf-8")
    if "onda" not in meta and info["audio_tracks"]:
        print("[3/3] Lendo o áudio para desenhar a onda...")
        meta["onda"] = _make_wave(src, audio)
        meta_file.write_text(json.dumps(meta), encoding="utf-8")
    print("Pronto.")
    return {"ok": True}


def _make_proxy(src: Path, info: dict, audio: int, out: Path) -> str:
    ffmpeg = video._tool("ffmpeg")
    plays = info["vcodec"] == "h264" and info["acodec"] in ("aac", "mp3", "opus", None)
    if plays and src.suffix.lower() == ".mp4" and info["audio_tracks"] <= 1:
        return "original"  # o navegador já toca o arquivo como está
    tmp = out.with_suffix(".tmp.mp4")
    maps = ["-map", "0:v:0"] + (["-map", f"0:a:{audio}"] if info["audio_tracks"] else [])
    if plays:  # só troca o "envelope" (MKV -> MP4), sem recodificar: segundos
        cmd = [ffmpeg, "-y", "-v", "error", "-i", str(src), *maps, "-c", "copy", str(tmp)]
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode == 0:
            tmp.replace(out)
            return "proxy"
    # Codec que o navegador não toca (HEVC, AV1...): versão leve em 720p.
    base = [ffmpeg, "-y", "-v", "error", "-i", str(src), *maps, "-vf", "scale=-2:720", "-g", "60",
            "-c:a", "aac", "-b:a", "128k"]
    result = subprocess.run([*base, "-c:v", "h264_nvenc", "-cq", "28", str(tmp)], capture_output=True)
    if result.returncode != 0:
        subprocess.run([*base, "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", str(tmp)], check=True)
    tmp.replace(out)
    return "proxy"


def _make_filmstrip(src: Path, info: dict, out: Path) -> dict:
    """Uma imagem com uma miniatura a cada `intervalo` segundos (só quadros-chave: rápido)."""
    interval = max(4.0, info["duration"] / 300)
    cols = 20
    count = int(info["duration"] // interval) + 1
    rows = (count + cols - 1) // cols
    tw, th = 160, 90
    cmd = [video._tool("ffmpeg"), "-y", "-v", "error", "-skip_frame", "nokey", "-i", str(src), "-an", "-sn",
           "-vf", f"fps=1/{interval:.3f},scale={tw}:{th},tile={cols}x{rows}", "-frames:v", "1", "-q:v", "5", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)
    return {"intervalo": interval, "colunas": cols, "linhas": rows, "largura": tw, "altura": th, "total": count}


def _make_wave(src: Path, audio: int) -> list[int]:
    rate = 2000
    cmd = [video._tool("ffmpeg"), "-v", "error", "-i", str(src), "-map", f"0:a:{audio}", "-ac", "1",
           "-ar", str(rate), "-f", "f32le", "pipe:1"]
    data = np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, dtype=np.float32)
    step = int(rate * _ONDA_PASSO)
    n = len(data) // step
    if not n:
        return []
    rms = np.sqrt(np.mean(data[: n * step].reshape(n, step) ** 2, axis=1))
    db = 20 * np.log10(np.maximum(rms, 1e-5))
    return [int(v) for v in np.clip((db + 50) * 2, 0, 100)]  # -50 dB..0 dB -> 0..100


def media_path(cfg: dict, pid: str, name: str) -> Path:
    p = load(cfg, pid)
    if name == "proxy.mp4":
        meta_file = _media_dir(cfg, pid) / "midia.json"
        meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
        if meta.get("proxy") == "original":
            return Path(p["video"])
    if name not in ("proxy.mp4", "miniaturas.jpg"):
        raise KeyError("arquivo inválido")
    path = _media_dir(cfg, pid) / name
    if not path.is_file():
        raise KeyError("ainda não preparado")
    return path


def _quiet(cfg: dict, pid: str):
    """quiet(a, b): esse pedaço da gravação está sem ação no áudio? (onda abaixo do normal)"""
    meta_file = _media_dir(cfg, pid) / "midia.json"
    wave = json.loads(meta_file.read_text(encoding="utf-8")).get("onda") if meta_file.exists() else None
    if not wave:
        return None
    values = np.array(wave, dtype=float)
    normal = float(np.median(values))

    def quiet(a: float, b: float) -> bool:
        part = values[int(a / _ONDA_PASSO): max(int(a / _ONDA_PASSO) + 1, int(b / _ONDA_PASSO))]
        return part.size == 0 or float(np.percentile(part, 90)) < normal + 8
    return quiet


# --- Lances ----------------------------------------------------------------------------------

def find(cfg: dict, pid: str, opts: dict) -> dict:
    from .process import find_moments
    from .sync import parse_manual

    p = load(cfg, pid)
    src = Path(p["video"])
    manual = parse_manual(opts["sincronia"]) if opts.get("sincronia") else None
    found = find_moments(cfg, src, match_id=opts.get("partida") or None, player=opts.get("jogador") or None,
                         everyone=bool(opts.get("todos")), manual_sync=manual)
    if not found:
        raise RuntimeError("não achei a partida deste vídeo (veja os detalhes)")
    patch(cfg, pid, lambda p: p.update(analises=found, analise=0))
    return {"partidas": len(found), "lances": len(found[0]["lances"])}


def _offset(analysis: dict | None) -> float:
    """tempo_no_video = tempo_de_jogo + offset (mediana das leituras do relógio)."""
    if not analysis or not analysis.get("relogio"):
        return 0.0
    offsets = sorted(v - g for v, g in analysis["relogio"])
    return offsets[len(offsets) // 2]


def game_clock(analysis: dict | None, video_t: float) -> float | None:
    if not analysis or not analysis.get("relogio"):
        return None
    v, g = min(analysis["relogio"], key=lambda r: abs(r[0] - video_t))
    return video_t - v + g


# --- Exportar ----------------------------------------------------------------------------------

def _slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_") or "trecho"


def _mmss(seconds: float | None) -> str:
    if seconds is None:
        return "--m--s"
    return f"{int(seconds // 60):02d}m{int(seconds % 60):02d}s"


def _music(cfg: dict, choice: str, seed: str) -> Path | None:
    if not choice:
        return None
    folder = output_dir(cfg) / "musicas"
    folder.mkdir(parents=True, exist_ok=True)
    songs = sorted(f for f in folder.iterdir() if f.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"))
    if choice != "auto":
        named = folder / Path(choice).name
        return named if named in songs else None
    if not songs:
        return None
    return songs[int(hashlib.sha1(seed.encode()).hexdigest(), 16) % len(songs)]


def music_list(cfg: dict) -> dict:
    folder = output_dir(cfg) / "musicas"
    folder.mkdir(parents=True, exist_ok=True)
    return {"pasta": str(folder),
            "arquivos": sorted(f.name for f in folder.iterdir()
                               if f.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"))}


def _job(cfg: dict, p: dict, t: dict, preset: dict, out: Path, info: dict, words: list,
         camera: list | None) -> edit.Job:
    a = _analysis(p)
    mic = cfg["subtitles"]["mic_track"]
    mic_index = mic - 1 if 1 <= mic <= info["audio_tracks"] else None
    moments = a["lances"] if a else []
    inside = [m for m in moments if t["inicio"] <= m["video"] <= t["fim"]]
    head = edit.headline(inside)
    clock = game_clock(a, head["video"] if head else t["inicio"])
    label_text = t["titulo"] or (head["label"] if head else "")
    label = f"{label_text} · {int(clock // 60)}:{int(clock % 60):02d}" if label_text and clock is not None else label_text
    return edit.Job(
        src=Path(p["video"]), info=info, start=t["inicio"], end=t["fim"], preset=preset, out=out,
        vcfg=cfg["video"], audio_index=min(cfg["video"]["audio_track"], max(info["audio_tracks"], 1)) - 1,
        mic_index=mic_index, moments=moments, lance=t.get("lance"), title=t["titulo"], label=label,
        words=words, camera=camera, music=_music(cfg, preset["audio"]["musica"], t["id"]),
        quiet=_quiet(cfg, p["id"]), words_per_line=cfg["subtitles"]["words_per_line"],
    )


def plan(cfg: dict, pid: str, trecho: dict) -> dict:
    """Mapa de velocidade + destaques de um trecho, para a prévia do Estúdio."""
    p = load(cfg, pid)
    t = _clean_trecho(trecho, p["duracao"])
    if not t:
        raise KeyError("trecho inválido")
    preset = presets.resolve(cfg, t["preset"], t["ajustes"])
    info = {"width": p["largura"], "height": p["altura"], "fps": p["fps"], "audio_tracks": p["faixas_audio"],
            "duration": p["duracao"]}
    job = _job(cfg, p, t, preset, Path("x.mp4"), info, [], None)
    result = edit.plan(job)
    cam = _camera(cfg, pid, t, preset["camera"]["suavidade"]) if preset["camera"]["seguir"] and Path(p["video"]).is_file() else None
    words = [w for w in p["fala"]["palavras"] if t["inicio"] <= w[0] <= t["fim"]]
    return {**result, "preset": preset, "camera": cam, "fala": words, "rotulo": job.label,
            "musica": job.music.name if job.music else None}


def _words(cfg: dict, p: dict, t: dict, info: dict, transcriber_factory) -> list:
    """Fala (faixa do mic) do trecho, transcrita uma vez e guardada no projeto."""
    mic = cfg["subtitles"]["mic_track"]
    if not (1 <= mic <= info["audio_tracks"]) or not cfg["subtitles"]["voice"] or transcriber_factory is None:
        return []
    fala = p["fala"]
    covered = any(a <= t["inicio"] + 0.01 and b >= t["fim"] - 0.01 for a, b in fala["faixas"])
    if not covered:
        print("  Transcrevendo a sua fala...")
        words = transcriber_factory().words(video.extract_audio(Path(p["video"]), t["inicio"],
                                                                 t["fim"] - t["inicio"], mic - 1))
        new = [[round(t["inicio"] + s, 3), round(t["inicio"] + e, 3), w] for s, e, w in words]
        fala["palavras"] = sorted([w for w in fala["palavras"] if not (t["inicio"] <= w[0] <= t["fim"])] + new)
        fala["faixas"].append([t["inicio"], t["fim"]])
    return [w for w in fala["palavras"] if t["inicio"] <= w[0] <= t["fim"]]


def _camera(cfg: dict, pid: str, t: dict, softness: float) -> list | None:
    """Trajetória da câmera do trecho. As amostras (barras de vida) ficam guardadas no
    projeto por instante da gravação: mexer nas bordas do trecho só analisa o pedaço novo."""
    from . import camera
    with _locks.setdefault(pid, threading.RLock()):
        p = load(cfg, pid)
        store = p.get("camera") or {}
        first, last = int(t["inicio"] / camera.STEP), int(t["fim"] / camera.STEP)
        missing = [i for i in range(first, last + 1) if str(i) not in store]
        if missing:
            a, b = missing[0] * camera.STEP, (missing[-1] + 1) * camera.STEP
            print(f"  Seguindo a luta na tela ({b - a:.0f} s de vídeo)...")
            found = {str(round(tt / camera.STEP)): [cx, cy, w]
                     for tt, cx, cy, w in camera.analyze(Path(p["video"]), a, b)}
            store = patch(cfg, pid, lambda q: q.setdefault("camera", {}).update(found))["camera"]
        samples = [[i * camera.STEP, *store[str(i)]] for i in range(first, last + 1) if str(i) in store]
    return camera.smooth(samples, softness)


def _export_folder(cfg: dict, p: dict) -> tuple[Path, dict]:
    a = _analysis(p)
    src = Path(p["video"])
    if a and a.get("campeao"):
        when = datetime.fromisoformat(a["inicio_partida"])
        name = f"{when:%Y-%m-%d_%H%M}_{a['campeao']}_{a['resultado']}_estudio"
    else:
        from .sync import recording_start
        when = datetime.fromtimestamp(recording_start(src, p["duracao"]))
        name = f"{when:%Y-%m-%d_%H%M}_{_slug(src.stem)}_estudio"
    folder = output_dir(cfg) / "cortes" / name
    folder.mkdir(parents=True, exist_ok=True)
    manifest = folder / "cortes.json"
    meta = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {
        "campeao": a.get("campeao") if a else None, "resultado": a.get("resultado") if a else None,
        "inicio_partida": a.get("inicio_partida") if a else when.isoformat(timespec="minutes"),
        "partida": a.get("partida") if a else None, "video": str(src), "foco": a.get("foco") if a else None,
        "estudio": p["id"], "cortes": [],
    }
    return folder, meta


def export(cfg: dict, pid: str, ids: list[str], mode: str, transcriber_factory=None) -> dict:
    """mode: "preset" (cada trecho com o seu preset), "cru" (original, sem efeito) ou
    "compilado" (todos num vídeo 16:9)."""
    p = load(cfg, pid)
    src = Path(p["video"])
    if not src.is_file():
        raise RuntimeError("a gravação não está mais no lugar")
    chosen = [t for t in p["trechos"] if t["id"] in ids] if ids else list(p["trechos"])
    chosen.sort(key=lambda t: t["inicio"])
    if not chosen:
        raise RuntimeError("nenhum trecho para exportar")
    info = video.probe(src)
    a = _analysis(p)
    off = _offset(a)
    folder, meta = _export_folder(cfg, p)
    made = []
    done = {}

    parts = []
    for i, t in enumerate(chosen, 1):
        if mode == "cru":
            preset = None
        else:
            preset = presets.resolve(cfg, t["preset"], t["ajustes"])
            if mode == "compilado" and preset["formato"] != "original":
                preset = presets.resolve(cfg, "compilado")
        inside = [m for m in (a["lances"] if a else []) if t["inicio"] <= m["video"] <= t["fim"]]
        head = edit.headline(inside)
        name_base = t["titulo"] or (head["label"] if head else "trecho")
        clock = game_clock(a, head["video"] if head else t["inicio"])
        name = f"{_slug(name_base)}_{_mmss(clock)}"
        print(f"[{i}/{len(chosen)}] {name_base} ({t['fim'] - t['inicio']:.0f} s)")

        if mode == "cru":
            out = folder / f"{name}_original.mp4"
            edit.render_raw(src, t["inicio"], t["fim"], out, cfg["video"])
            result = {"duracao": t["fim"] - t["inicio"], "legenda": [], "impactos": [], "resolucao": [info["width"], info["height"]]}
        else:
            words = _words(cfg, p, t, info, transcriber_factory) if preset["legenda"]["fala"] else []
            patch(cfg, pid, lambda q: q.update(fala=p["fala"]))  # transcrição fica mesmo se o render falhar
            camera = _camera(cfg, pid, t, preset["camera"]["suavidade"]) if preset["camera"]["seguir"] else None
            suffix = "" if preset["formato"] == "vertical" else "_16x9"
            out = (Path(_tmpdir(cfg)) / f"{t['id']}.mp4") if mode == "compilado" else folder / f"{name}{suffix}.mp4"
            result = edit.render(_job(cfg, p, t, preset, out, info, words, camera))
        if mode == "compilado":
            parts.append((t, out, result, head, inside))
            continue
        entry = _entry(t, mode, preset, out, result, head, inside, off)
        meta["cortes"] = [c for c in meta["cortes"] if not (c.get("trecho") == t["id"] and c.get("modo") == mode)]
        meta["cortes"].append(entry)
        done[f"{t['id']}:{mode}"] = {"pasta": folder.name, "arquivo": out.name, "quando": time.time()}
        made.append(out.name)

    if mode == "compilado":
        transition = presets.resolve(cfg, "compilado")["transicao"]["entre"]
        stamp = datetime.now().strftime("%H%M%S")
        out = folder / f"compilado_{len(parts)}_trechos_{stamp}.mp4"
        print(f"  Juntando {len(parts)} trechos...")
        total = edit.render_compilation([x[1] for x in parts], out, cfg["video"], transition)
        for x in parts:
            x[1].unlink(missing_ok=True)
        moments = [m for x in parts for m in x[4]]
        meta["cortes"].append({
            "nome": out.stem, "files": [out.name], "layout": None, "srt": None, "label": "COMPILADO",
            "titulo": f"Compilado ({len(parts)} plays)", "legenda": [], "legenda_gravada": True,
            "score": sum(m["score"] for m in moments), "game_time": [chosen[0]["inicio"] - off, chosen[-1]["fim"] - off],
            "video_time": [chosen[0]["inicio"], chosen[-1]["fim"]], "offset": off, "moments": _moments(moments, off),
            "modo": "compilado", "duracao_final": total, "lance_saida": 1.0, "formato": "original",
        })
        made.append(out.name)

    meta["cortes"].sort(key=lambda c: c["video_time"][0])
    _save_manifest(folder, meta)
    patch(cfg, pid, lambda q: q.setdefault("exportados", {}).update(done))
    print(f"  Pronto: {folder}")
    return {"pasta": folder.name, "arquivos": made}


def _tmpdir(cfg: dict) -> Path:
    path = output_dir(cfg) / ".cache" / "compilado"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _moments(moments: list[dict], off: float) -> list[dict]:
    return [{"time": m["video"] - off, "score": m["score"], "key": m.get("key", ""), "label": m["label"]}
            for m in moments]


def _entry(t: dict, mode: str, preset: dict | None, out: Path, result: dict, head: dict | None,
           inside: list[dict], off: float) -> dict:
    hits = result.get("impactos") or []
    return {
        "nome": out.stem, "files": [out.name],
        "layout": preset["layout"] if preset and preset["formato"] == "vertical" else None,
        "formato": "original" if not preset or preset["formato"] == "original" else "vertical",
        "srt": None, "label": head["label"] if head else "TRECHO", "titulo": t["titulo"],
        "legenda": result.get("legenda") or [], "legenda_gravada": True,
        "score": sum(m["score"] for m in inside),
        "game_time": [t["inicio"] - off, t["fim"] - off], "video_time": [t["inicio"], t["fim"]], "offset": off,
        "moments": _moments(inside, off), "trecho": t["id"], "modo": mode,
        "preset": preset["nome"] if preset else "Original (cru)",
        "duracao_final": result["duracao"],
        # miniatura logo depois do lance (no instante exato pega o flash branco)
        "lance_saida": min(result["duracao"] - 0.2, max(hits, key=lambda h: h["score"])["out"] + 0.5) if hits
        else result["duracao"] / 2,
    }


def _save_manifest(folder: Path, meta: dict) -> None:
    tmp = folder / "cortes.json.tmp"
    tmp.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(folder / "cortes.json")


# --- Gravações -------------------------------------------------------------------------------

def recordings(cfg: dict) -> list[dict]:
    """Gravações da pasta + vídeos abertos de outras pastas, com o projeto de cada uma."""
    projects = {p["video"].lower(): p for p in list_projects(cfg)}
    folder = recordings_dir(cfg)
    items, seen = [], set()
    for path in folder.iterdir():
        if not path.is_file() or path.suffix.lower() not in VIDEO_EXTS:
            continue
        key = str(path.resolve()).lower()
        seen.add(key)
        stat = path.stat()
        try:
            duration = library.probe(path)["duration"]
        except (subprocess.CalledProcessError, KeyError, ValueError):
            duration = None  # ainda gravando ou corrompido
        items.append({"nome": path.name, "caminho": str(path.resolve()), "tamanho": stat.st_size,
                      "modificado": stat.st_mtime, "duracao": duration, "projeto": projects.get(key)})
    for key, proj in projects.items():
        if key not in seen and proj["existe"]:
            path = Path(proj["video"])
            stat = path.stat()
            items.append({"nome": path.name, "caminho": str(path), "tamanho": stat.st_size,
                          "modificado": stat.st_mtime, "duracao": proj["duracao"], "projeto": proj,
                          "fora": True})
    return sorted(items, key=lambda r: r["modificado"], reverse=True)
