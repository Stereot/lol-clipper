"""Analisa um vídeo já gravado: acha a partida na API da Riot, alinha com o relógio do
jogo e gera os cortes."""

import json
import math
import re
import tempfile
import time
import unicodedata
from datetime import datetime
from pathlib import Path

from . import effects, video
from .config import output_dir, recordings_dir
from .highlights import find_clips, timeline_moments
from .riot import Riot, RiotError, game_window, participant
from .subtitles import blocks_from_words, build_ass, build_srt
from .sync import Reading, Sync, clock_readings, normalize, recording_start, screen_text

VIDEO_EXTS = {".mkv", ".mp4", ".mov", ".flv", ".ts"}
# Diferença aceita entre o "0:00" visto no vídeo e o início da partida segundo a Riot:
# relógio do PC um pouco errado (-60 s) até o atraso do modo espectador, que nos
# vídeos medidos variou de 2 a 6 min (dá para pausar e voltar assistindo).
_ZERO_TOLERANCE = (-60, 600)

_transcriber = None


def _get_transcriber(scfg: dict):
    global _transcriber
    if _transcriber is None:
        from .subtitles import Transcriber
        _transcriber = Transcriber(scfg)
    return _transcriber


def _slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def _mmss(seconds: float) -> str:
    return f"{int(seconds // 60):02d}:{int(seconds % 60):02d}"


def _candidates(riot: Riot, puuids: dict[str, str], rec_start: float, rec_end: float) -> list[dict]:
    seen, matches = set(), []
    for puuid in puuids.values():
        for match_id in riot.match_ids(puuid, rec_start - 2 * 3600, rec_end + 3600):
            if match_id not in seen:
                seen.add(match_id)
                matches.append(riot.match(match_id))
    return matches


def _assign(matches: list[dict], readings: list[Reading], rec_start: float) -> list[tuple[dict, list[Reading]]]:
    """Partidas que aparecem no vídeo (ao vivo ou como espectador), cada uma com as
    leituras do relógio que são dela. Um vídeo pode ter mais de uma partida."""
    plan = []
    for match in matches:
        start, _ = game_window(match)
        duration = match["info"]["gameDuration"]
        own = [r for r in readings
               if _ZERO_TOLERANCE[0] <= rec_start + r.offset - start <= _ZERO_TOLERANCE[1]
               and r.game <= duration + 30]
        if own:
            plan.append((match, own))
    return plan


def _replay_match(matches: list[dict], readings: list[Reading], rec_start: float,
                  src: Path, info: dict) -> tuple[dict, int] | None:
    """Replay aberto depois da partida. Candidatas: as que já tinham acabado quando a
    gravação começou e duraram pelo menos até o relógio lido. Confirma pelos nomes dos
    jogadores na tela, exigindo os dois times: o mesmo grupo de amigos joga várias
    partidas juntas (e treinos personalizados, que a API da Riot não tem)."""
    latest_read = max(r.game for r in readings)
    done = [m for m in matches
            if game_window(m)[1] <= rec_start + 60 and m["info"]["gameDuration"] + 30 >= latest_read]
    if not done:
        return None
    text = screen_text(src, [readings[0].video, readings[-1].video], info["width"], info["height"])
    for match in sorted(done, key=lambda m: game_window(m)[1], reverse=True):
        hits = {100: 0, 200: 0}
        for p in match["info"]["participants"]:
            name = normalize(p.get("riotIdGameName") or "")
            if len(name) >= 4 and name in text:
                hits[p["teamId"]] = hits.get(p["teamId"], 0) + 1
        if min(hits.values()) >= 2 and sum(hits.values()) >= 5:
            return match, sum(hits.values())
    return None


def _free_dir(base: Path, src: Path) -> Path:
    """Pasta da partida para este vídeo. Outro vídeo da mesma partida (replay, gravação
    dividida em dois arquivos) ganha _2, _3...; o mesmo vídeo reprocessado reusa a sua."""
    for n in range(1, 100):
        path = base if n == 1 else base.with_name(f"{base.name}_{n}")
        manifest = path / "cortes.json"
        if not manifest.exists():
            return path
        if json.loads(manifest.read_text(encoding="utf-8")).get("video") == str(src.resolve()):
            return path
    return base


def _focus(match: dict, puuids: dict[str, str]) -> tuple[int | None, str | None]:
    for riot_id, puuid in puuids.items():
        p = participant(match, puuid)
        if p:
            return p["participantId"], riot_id
    return None, None


def _plan(cfg: dict, src: Path, info: dict, *, match_id: str | None = None, player: str | None = None,
          manual_sync: Reading | None = None) -> tuple[Riot, dict[str, str], list[tuple[dict, Sync]]]:
    """Acha a(s) partida(s) do vídeo na Riot e alinha cada uma com o relógio do jogo."""
    duration = info["duration"]
    rec_start = recording_start(src, duration)
    rec_end = rec_start + duration

    # A API primeiro: se a chave estiver vencida, não adianta gastar tempo lendo o vídeo.
    riot = Riot(cfg, output_dir(cfg) / "riot")
    accounts = ([player] if player else []) + [a for a in cfg["riot"]["contas"] if a != player]
    if not accounts and not match_id:
        raise RiotError('Nenhuma conta configurada: preencha "contas" em [riot] no config.toml, '
                        "ou use --jogador / --partida.")
    puuids = {acc: riot.puuid(acc) for acc in accounts}

    if manual_sync:
        readings, max_gap = [manual_sync], math.inf
    else:
        print("  Lendo o relógio do jogo no vídeo...")
        readings, step = clock_readings(src, duration, info["width"], info["height"])
        max_gap = max(30.0, 3 * step)
        if not readings:
            # No modo espectador o atraso varia de 2 a 6 min, então o horário do arquivo não
            # basta: sem o relógio na tela, os cortes cairiam em momentos errados.
            print("  ! Não achei o relógio do jogo na tela (HUD escondido?). Sem ele não dá para saber "
                  "onde estão os lances. Grave com o HUD visível, ou informe um instante com "
                  '--sincronia "VIDEO=JOGO".')
            return riot, puuids, []
        print(f"  Relógio lido em {len(readings)} pontos "
              f"({_mmss(min(r.game for r in readings))} a {_mmss(max(r.game for r in readings))} de jogo).")

    if match_id:
        plan = [(riot.match(match_id), readings)]
    else:
        matches = _candidates(riot, puuids, rec_start, rec_end)
        plan = _assign(matches, readings, rec_start)
        if not plan and (replay := _replay_match(matches, readings, rec_start, src, info)):
            match, hits = replay
            print(f"  É um replay da partida {match['metadata']['matchId']} "
                  f"({hits} nomes de jogadores na tela batem com ela).")
            plan = [(match, readings)]
    if not plan:
        print("  ! Nenhuma partida dessas contas coincide com o vídeo. Se for de outra pessoa, ponha a "
              "conta dela em [riot] contas ou use --partida (IDs em: python -m lol_clipper partidas).")
    return riot, puuids, [(match, Sync(own, max_gap)) for match, own in plan]


def find_moments(cfg: dict, src: Path, *, match_id: str | None = None, player: str | None = None,
                 everyone: bool = False, manual_sync: Reading | None = None) -> list[dict]:
    """Só acha os lances (lista ampla), sem gerar vídeo: é o que o Estúdio usa.
    Uma entrada por partida encontrada no vídeo, com os lances já no tempo do vídeo."""
    info = video.probe(src)
    print(f"\n{src.name}: {info['duration'] / 60:.1f} min")
    riot, puuids, plan = _plan(cfg, src, info, match_id=match_id, player=player, manual_sync=manual_sync)
    found = []
    for match, sync in plan:
        match_id_ = match["metadata"]["matchId"]
        focus, focus_id = (None, None) if everyone else _focus(match, puuids)
        p = next((p for p in match["info"]["participants"] if p["participantId"] == focus), None)
        moments = timeline_moments(match, riot.timeline(match_id_), focus, cfg["scores"], wide=True)
        items = []
        for m in moments:
            v = sync.video_time(m.time)
            if v is not None and 0 <= v <= info["duration"]:
                items.append({**m.__dict__, "video": round(v, 2)})
        started = datetime.fromtimestamp(game_window(match)[0])
        print(f"  Partida {match_id_} de {started:%d/%m %H:%M}: {len(items)} lances no vídeo"
              f"{f' (de {len(moments)} da partida)' if len(items) < len(moments) else ''}.")
        found.append({
            "partida": match_id_,
            "inicio_partida": started.isoformat(timespec="minutes"),
            "foco": focus_id or "todos",
            "campeao": p["championName"] if p else None,
            "resultado": ("Vitoria" if p.get("win") else "Derrota") if p else None,
            "kda": [p.get("kills", 0), p.get("deaths", 0), p.get("assists", 0)] if p else None,
            "relogio": [[r.video, r.game] for r in sync.readings],
            "lances": items,
        })
    return found


def process_video(cfg: dict, src: Path, *, match_id: str | None = None, player: str | None = None,
                  everyone: bool = False, manual_sync: Reading | None = None,
                  layouts: list[str] | None = None, subtitles: bool = True) -> list[Path]:
    """Gera os cortes de um vídeo (modo antigo, pelo CLI). Retorna as pastas criadas."""
    info = video.probe(src)
    print(f"\n{src.name}: {info['duration'] / 60:.1f} min, gravado em "
          f"{datetime.fromtimestamp(recording_start(src, info['duration'])):%d/%m/%Y %H:%M}")
    riot, puuids, plan = _plan(cfg, src, info, match_id=match_id, player=player, manual_sync=manual_sync)
    outputs = []
    for match, sync in plan:
        out = _process_match(cfg, src, info, riot, match, sync, puuids, everyone, layouts, subtitles)
        if out:
            outputs.append(out)
    return outputs


def _process_match(cfg: dict, src: Path, info: dict, riot: Riot, match: dict, sync: Sync,
                   puuids: dict[str, str], everyone: bool, layouts: list[str] | None,
                   subtitles: bool) -> Path | None:
    match_id = match["metadata"]["matchId"]
    focus, focus_id = (None, None) if everyone else _focus(match, puuids)
    started = datetime.fromtimestamp(game_window(match)[0])
    if focus is None:
        who = "todos os jogadores"
        folder = f"{started:%Y-%m-%d_%H%M}_{match_id}_Todos"
    else:
        p = next(p for p in match["info"]["participants"] if p["participantId"] == focus)
        who = f"{focus_id} ({p['championName']})"
        name = f"{p['championName']}_{'Vitoria' if p.get('win') else 'Derrota'}"
        if cfg["riot"]["contas"][:1] != [focus_id]:  # partida de outra pessoa: põe o nome dela
            name = f"{_slug(focus_id.split('#')[0])}_{name}"
        folder = f"{started:%Y-%m-%d_%H%M}_{name}"
    print(f"  Partida {match_id} de {started:%d/%m %H:%M}, foco em {who}.")

    clips = find_clips(timeline_moments(match, riot.timeline(match_id), focus, cfg["scores"]), cfg)
    if not clips:
        print("  Nenhum lance passou da nota mínima nesta partida.")
        return None

    # Só entram os lances que estão no vídeo (a gravação pode cobrir só parte da partida).
    windows = []
    for clip in clips:
        inside = [(m, v) for m in clip.moments
                  if (v := sync.video_time(m.time)) is not None and 0 <= v <= info["duration"]]
        if not inside:
            continue
        (first, v_first), (last, v_last) = inside[0], inside[-1]
        start = max(0.0, v_first - (first.time - clip.start))
        end = min(info["duration"], v_last + (clip.end - last.time))
        if end - start >= 3:
            windows.append((clip, start, end, v_first - first.time))
    if len(windows) < len(clips):
        print(f"  {len(clips) - len(windows)} lance(s) bons da partida ficaram fora do vídeo.")
    if not windows:
        return None

    out_dir = _free_dir(output_dir(cfg) / "cortes" / folder, src)
    out_dir.mkdir(parents=True, exist_ok=True)
    vcfg, scfg = cfg["video"], cfg["subtitles"]
    layouts = layouts or [cfg["clips"]["layout"]]
    audio_index = min(vcfg["audio_track"], max(info["audio_tracks"], 1)) - 1
    # Só legenda a fala se houver a faixa só do microfone; sem ela o Whisper transcreveria
    # o áudio do jogo (falas dos campeões, locutor).
    has_mic = 1 <= scfg["mic_track"] <= info["audio_tracks"]
    mic_index = scfg["mic_track"] - 1
    transcribe = subtitles and scfg["voice"] and has_mic
    if subtitles and scfg["voice"] and not has_mic:
        print(f"  Vídeo sem a faixa {scfg['mic_track']} (microfone): os cortes saem só com o título.")

    manifest = []
    for i, (clip, start, end, offset) in enumerate(windows, 1):
        head = clip.headline
        minute = f"{int(head.time // 60):02d}m{int(head.time % 60):02d}s"
        name = f"{i:02d}_{_slug(head.label)}_{minute}"
        print(f"  [{i}/{len(windows)}] {head.label} aos {minute} (nota {clip.score:.0f})")

        words = []
        if transcribe:
            words = _get_transcriber(scfg).words(video.extract_audio(src, start, end - start, mic_index))
        blocks = blocks_from_words(words, scfg["words_per_line"], end - start)
        srt = out_dir / f"{name}.srt"
        if blocks:
            build_srt(srt, blocks)
        else:
            srt.unlink(missing_ok=True)  # sobra de um processamento anterior
            srt = None

        title = head.label if scfg["title"] else ""
        fx = {**effects.from_config(cfg), "zoom_em": head.time + offset}  # zoom no lance principal
        files = []
        with tempfile.TemporaryDirectory() as tmp:
            ass = None
            if subtitles and scfg["burn"]:
                ass = Path(tmp) / "legenda.ass"
                build_ass(ass, end - start, title, blocks, fx)
            for layout in layouts:
                suffix = f"_{layout}" if len(layouts) > 1 else ""
                out = out_dir / f"{name}{suffix}.mp4"
                video.render_clip(src, start, end - start, out, layout, vcfg, audio_index, ass,
                                  efeitos=fx, impact_at=fx["zoom_em"] - start)
                files.append(out.name)

        manifest.append({
            "nome": name,
            "files": files,
            "layout": layouts[0] if len(layouts) == 1 else None,
            "srt": srt.name if srt else None,
            "label": head.label,
            "titulo": title,
            "legenda": [list(b) for b in blocks],
            "legenda_gravada": bool(subtitles and scfg["burn"]),
            "score": clip.score,
            "game_time": [clip.start, clip.end],
            "video_time": [start, end],
            "offset": offset,  # tempo_no_video = tempo_de_jogo + offset
            "efeitos": fx,
            "moments": [m.__dict__ for m in clip.moments],
        })

    player = None if focus is None else p
    meta = {
        "campeao": player["championName"] if player else None,
        "resultado": ("Vitoria" if player.get("win") else "Derrota") if player else None,
        "partida": match_id,
    }
    if (cfg.get("ia") or {}).get("post_automatico"):
        from .post import write as write_post
        for entry in manifest:
            print(f"  Post de {entry['titulo'] or entry['label']}...")
            entry["post"] = write_post(cfg, meta, entry)
    (out_dir / "cortes.json").write_text(json.dumps({
        "campeao": player["championName"] if player else None,
        "resultado": ("Vitoria" if player.get("win") else "Derrota") if player else None,
        "inicio_partida": started.isoformat(timespec="minutes"),
        "partida": match_id,
        "video": str(src.resolve()),
        "foco": focus_id or "todos",
        "leituras_do_relogio": len(sync.readings),
        "cortes": manifest,
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  Cortes prontos em: {out_dir}")
    return out_dir


# --- Controle de quais gravações já foram processadas -------------------------------------

def _done_path(cfg: dict) -> Path:
    return output_dir(cfg) / "processados.json"


def _load_done(cfg: dict) -> dict:
    path = _done_path(cfg)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def pending_videos(cfg: dict, redo: bool = False) -> list[Path]:
    """Vídeos da pasta de gravações que ainda não viraram cortes, do mais antigo ao mais novo."""
    folder = recordings_dir(cfg)
    if not folder.is_dir():
        print(f"Pasta de gravações não encontrada: {folder}")
        return []
    done = _load_done(cfg)
    now = time.time()
    videos = []
    for p in sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime):
        if not p.is_file() or p.suffix.lower() not in VIDEO_EXTS:
            continue
        if now - p.stat().st_mtime < 60:
            continue  # provavelmente ainda está gravando
        entry = done.get(str(p.resolve()))
        if redo or not entry or entry.get("bytes") != p.stat().st_size:
            videos.append(p)
    return videos


def mark_done(cfg: dict, src: Path, outputs: list[Path]) -> None:
    done = _load_done(cfg)
    done[str(src.resolve())] = {
        "bytes": src.stat().st_size,
        "processado_em": datetime.now().isoformat(timespec="seconds"),
        "cortes": [str(o) for o in outputs],
    }
    _done_path(cfg).write_text(json.dumps(done, indent=2, ensure_ascii=False), encoding="utf-8")
