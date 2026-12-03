"""Renderizador do Estúdio: um trecho da gravação + um preset -> vídeo pronto.

Tudo num ffmpeg só:
    trechos com velocidades diferentes (mapa de velocidade) -> concat
    -> câmera (crop que segue a luta) -> layout (vertical ou original)
    -> zoom/tremor/flash no lance -> fades -> legenda (ASS, no tempo de saída)
    áudio: o mesmo mapa (atempo) + sons de impacto + música que abaixa quando você fala.
"""

import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import effects, sons, video
from .subtitles import blocks_from_words, build_ass

V_W, V_H = 1080, 1920
_BLUR_BG = f"scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=8:2,scale={V_W}:{V_H}"


# --- Mapa de velocidade ---------------------------------------------------------------------

def _even(x: float) -> int:
    return max(2, int(x) // 2 * 2)


def headline(moments: list[dict]) -> dict | None:
    """O lance principal: maior nota; empate fica com o mais recente (como highlights.Clip)."""
    return max(reversed(moments), key=lambda m: m["score"]) if moments else None


def impacts(moments: list[dict], start: float, end: float, manual: float | None = None) -> list[dict]:
    """Instantes que ganham destaque (zoom, flash, som), em segundos desde o início do trecho.
    Abates, assistências de suporte, objetivos... (nota >= 9) e o lance principal; dois
    muito próximos viram um só."""
    inside = [m for m in moments if start <= m["video"] <= end]
    main = headline(inside)
    chosen = [{"t": m["video"] - start, "score": m["score"], "label": m["label"]}
              for m in inside if m["score"] >= 9 or m is main]
    if manual is not None and start <= manual <= end:
        chosen.append({"t": manual - start, "score": 1000, "label": "LANCE"})
    chosen.sort(key=lambda x: x["t"])
    out = []
    for c in chosen:
        if out and c["t"] - out[-1]["t"] < 1.5:
            if c["score"] > out[-1]["score"]:
                out[-1] = c
        else:
            out.append(c)
    return out


def speed_map(duration: float, hits: list[dict], ritmo: dict, quiet=None) -> list[list[float]]:
    """[[início, fim, velocidade], ...] cobrindo o trecho todo (tempos do trecho).
    velocidade 0 = parte cortada. quiet(a, b) -> True se esse pedaço não tem ação no áudio."""
    parado, slow = ritmo["parado"], ritmo["camera_lenta"]
    windows = []  # (início, fim, prioridade, velocidade)
    if parado > 1.0:
        for h in hits:  # a preparação do lance em velocidade normal
            windows.append((h["t"] - 2.5, h["t"] + 1.5, 1, 1.0))
    if slow < 1.0:
        top = sorted(hits, key=lambda h: -h["score"])[:2]  # câmera lenta só nos 2 maiores
        for h in top:
            windows.append((h["t"] - ritmo["antes"], h["t"] + ritmo["depois"], 2, slow))
    cuts = sorted({0.0, duration, *(x for w in windows for x in w[:2] if 0 < x < duration)})
    segs = []
    for a, b in zip(cuts, cuts[1:]):
        mid = (a + b) / 2
        cover = [w for w in windows if w[0] <= mid < w[1]]
        speed = max(cover, key=lambda w: w[2])[3] if cover else parado
        if segs and segs[-1][2] == speed:
            segs[-1][1] = b
        else:
            segs.append([a, b, speed])

    # Pedaço acelerado curto entre dois lances vira velocidade normal (acelerar 0,5 s no meio
    # de uma luta só dá um tranco).
    for i in range(1, len(segs) - 1):
        a, b, s = segs[i]
        if s == parado and b - a < 1.5 and segs[i - 1][2] != parado and segs[i + 1][2] != parado:
            segs[i][2] = 1.0
    merged = []
    for seg in segs:
        if merged and merged[-1][2] == seg[2]:
            merged[-1][1] = seg[1]
        else:
            merged.append(seg)
    segs = merged

    # Corta o vazio: partes paradas longas e sem barulho perdem o miolo (fica 1 s de cada lado).
    gap = ritmo["corte_vazio"]
    if gap > 0:
        out = []
        for a, b, s in segs:
            if s == parado and b - a > gap + 2 and (quiet is None or quiet(a + 1, b - 1)):
                out += [[a, a + 1, s], [a + 1, b - 1, 0.0], [b - 1, b, s]]
            else:
                out.append([a, b, s])
        segs = out

    # Rampa: entre velocidades bem diferentes, um pedacinho com a velocidade do meio.
    smooth = []
    for i, (a, b, s) in enumerate(segs):
        nxt = segs[i + 1][2] if i + 1 < len(segs) else None
        if nxt and s and nxt and max(s, nxt) / min(s, nxt) >= 1.4 and b - a > 0.8:
            cut = min(0.3, (b - a) / 3)
            smooth += [[a, b - cut, s], [b - cut, b, round((s + nxt) / 2, 3)]]
        else:
            smooth.append([a, b, s])
    return [[round(a, 3), round(b, 3), s] for a, b, s in smooth if b - a >= 0.04]


def out_duration(segs: list[list[float]]) -> float:
    return sum((b - a) / s for a, b, s in segs if s > 0)


def to_out(segs: list[list[float]], t: float) -> float | None:
    """Segundo do trecho -> segundo do vídeo final (None se caiu numa parte cortada)."""
    acc = 0.0
    for a, b, s in segs:
        if t < a:
            break
        if t <= b:
            return None if s == 0 else acc + (t - a) / s
        if s > 0:
            acc += (b - a) / s
    return acc if segs and t >= segs[-1][1] else None


# --- Render ----------------------------------------------------------------------------------

@dataclass
class Job:
    src: Path
    info: dict                      # video.probe da gravação
    start: float                    # tempos da gravação (s)
    end: float
    preset: dict                    # presets.resolve(...)
    out: Path
    vcfg: dict                      # [video] do config
    audio_index: int                # faixa do áudio do jogo (0 = primeira)
    mic_index: int | None = None    # faixa só do microfone (ducking), se houver
    moments: list[dict] = field(default_factory=list)   # lances (com "video")
    lance: float | None = None      # lance marcado à mão (tempo da gravação)
    title: str = ""
    label: str = ""                 # rótulo do canto (compilado)
    words: list = field(default_factory=list)            # fala: [[início, fim, palavra]] tempo da gravação
    camera: list | None = None      # [[tempo da gravação, cx, cy]] centro normalizado 0..1
    music: Path | None = None
    quiet: object = None            # quiet(a, b) em tempo da gravação
    words_per_line: int = 3


def plan(job: Job) -> dict:
    """Mapa de velocidade e instantes de destaque, sem renderizar (a prévia usa o mesmo)."""
    p = job.preset
    dur = job.end - job.start
    hits = impacts(job.moments, job.start, job.end, job.lance)
    quiet = (lambda a, b: job.quiet(job.start + a, job.start + b)) if job.quiet else None
    segs = speed_map(dur, hits, p["ritmo"], quiet)
    return {"segmentos": segs, "impactos": hits, "duracao": out_duration(segs)}


def render(job: Job) -> dict:
    p = job.preset
    info = job.info
    dur = job.end - job.start
    mapping = plan(job)
    segs = mapping["segmentos"]
    total = mapping["duracao"]
    hits_out = [dict(h, out=o) for h in mapping["impactos"] if (o := to_out(segs, h["t"])) is not None]
    vertical = p["formato"] == "vertical"
    # Vertical em 30 fps por padrão: renderiza quase 2x mais rápido e a câmera lenta usa os
    # quadros extras de uma gravação em 60 fps (fica lisa em vez de repetir quadro).
    fps = min(info["fps"], float(job.vcfg.get("fps_vertical", 30)) if vertical else 60.0)
    fw, fh = (V_W, V_H) if vertical else (_even(info["width"]), _even(info["height"]))

    # Fala no tempo de saída.
    words_out = []
    for ws, we, w in job.words:
        a, b = to_out(segs, ws - job.start), to_out(segs, we - job.start)
        if a is not None and b is not None and b > a:
            words_out.append((a, b, w))
    blocks = blocks_from_words(words_out, job.words_per_line, total) if p["legenda"]["fala"] else []

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        inputs = ["-ss", f"{job.start:.3f}", "-t", f"{dur:.3f}", "-i", str(job.src.resolve())]
        graph = []

        # 1. Trechos com velocidade -> concat (vídeo, áudio do jogo e, se precisar, o mic)
        live = [s for s in segs if s[2] > 0]
        tracks = [("a", job.audio_index)]
        duck = bool(job.music) and p["audio"]["abaixar_na_fala"] and job.mic_index is not None
        if duck:
            tracks.append(("m", job.mic_index))
        has_audio = info["audio_tracks"] > 0
        if not has_audio:
            tracks = []
        k = len(live)
        graph.append(f"[0:v]split={k}" + "".join(f"[vs{i}]" for i in range(k)) if k > 1 else "[0:v]null[vs0]")
        for name, idx in tracks:
            src = f"[0:a:{idx}]aformat=sample_rates=48000:channel_layouts=stereo"
            graph.append(f"{src},asplit={k}" + "".join(f"[{name}s{i}]" for i in range(k)) if k > 1
                         else f"{src}[{name}s0]")
        for i, (a, b, s) in enumerate(live):
            graph.append(f"[vs{i}]trim=start={a:.3f}:end={b:.3f},setpts=(PTS-STARTPTS)/{s}[v{i}]")
            for name, _ in tracks:
                graph.append(f"[{name}s{i}]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS"
                             f"{_atempo(s)}[{name}{i}]")
        if tracks:
            pieces = "".join(f"[v{i}]" + "".join(f"[{name}{i}]" for name, _ in tracks) for i in range(k))
            outs = "[cv]" + "".join(f"[c{name}]" for name, _ in tracks)
            graph.append(f"{pieces}concat=n={k}:v=1:a={len(tracks)}{outs}")
        else:
            graph.append("".join(f"[v{i}]" for i in range(k)) + f"concat=n={k}:v=1:a=0[cv]")
        graph.append(f"[cv]fps={fps:g}[cvf]")

        # 2. Câmera + layout
        cam_file = None
        if p["camera"]["seguir"] and job.camera:
            cam_file = tmp / "camera.cmd"
            _camera_commands(cam_file, job, segs, _window(p, info))
        graph.append(_layout(p, info, "[cvf]", "[base]", cam_file is not None))

        # 3. Destaque, fades e legenda
        chain = _highlight_filters(p, hits_out, fw, fh)
        tr = p["transicao"]
        if tr["fade_entrada"] > 0:
            chain.append(f"fade=t=in:st=0:d={tr['fade_entrada']:.2f}")
        if tr["fade_saida"] > 0:
            chain.append(f"fade=t=out:st={max(0, total - tr['fade_saida']):.3f}:d={tr['fade_saida']:.2f}")
        leg = p["legenda"]
        fx = {**effects.DEFAULTS, "legenda": leg["modo"], "destaque": leg["destaque"], "fonte": leg["fonte"],
              "cor": leg["cor"], "altura": leg["altura"], "tamanho": leg["tamanho"], "zoom": False, "hook": False}
        title = job.title if leg["titulo"] else ""
        label = job.label if leg["rotulo"] else ""
        if title or label or blocks:
            ass = tmp / "legenda.ass"
            build_ass(ass, total, title or None, blocks, fx, res=(fw, fh), label=label or None)
            has_font = effects.copy_font(fx, tmp)
            chain.append("ass=legenda.ass" + (":fontsdir=." if has_font else ""))
        graph.append("[base]" + (",".join(chain) or "null") + "[vout]")

        # 4. Áudio: jogo + sons + música
        mix = []
        if has_audio:
            graph.append(f"[ca]volume={p['audio']['jogo']:.2f}[game]")
            mix.append("[game]")
        n_in = 1
        if p["destaque"]["som"] and hits_out:
            boom = n_in
            inputs += ["-i", str(sons.path("impacto"))]
            n_in += 1
            graph.append(f"[{boom}:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit={len(hits_out)}"
                         + "".join(f"[bs{i}]" for i in range(len(hits_out))))
            for i, h in enumerate(hits_out):
                ms = max(0, round(h["out"] * 1000) - 20)
                graph.append(f"[bs{i}]adelay={ms}|{ms},volume=0.9[b{i}]")
                mix.append(f"[b{i}]")
            slow_starts = [to_out(segs, a) for a, b, s in segs if 0 < s < 1]
            slow_starts = [t for t in slow_starts if t is not None and t > 0.3]
            if slow_starts:
                whoosh = n_in
                inputs += ["-i", str(sons.path("whoosh"))]
                n_in += 1
                graph.append(f"[{whoosh}:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit={len(slow_starts)}"
                             + "".join(f"[ws{i}]" for i in range(len(slow_starts))))
                for i, t in enumerate(slow_starts):
                    ms = max(0, round((t - 0.4) * 1000))
                    graph.append(f"[ws{i}]adelay={ms}|{ms},volume=0.6[w{i}]")
                    mix.append(f"[w{i}]")
        if job.music:
            mus = n_in
            inputs += ["-stream_loop", "-1", "-i", str(job.music.resolve())]
            n_in += 1
            vol = p["audio"]["musica_vol"]
            graph.append(f"[{mus}:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=0:{total:.3f},"
                         f"asetpts=PTS-STARTPTS,afade=t=in:d=0.5,afade=t=out:st={max(0, total - 1.2):.3f}:d=1.2,"
                         f"volume={vol:.2f}[mus]")
            if duck:
                graph.append("[cm]volume=2.5[sc]")
                graph.append("[mus][sc]sidechaincompress=threshold=0.02:ratio=8:attack=15:release=400[musd]")
                mix.append("[musd]")
            else:
                mix.append("[mus]")
        elif duck:
            graph.append("[cm]anullsink")
        if mix:
            afade = []
            if tr["fade_entrada"] > 0:
                afade.append(f"afade=t=in:d={tr['fade_entrada']:.2f}")
            if tr["fade_saida"] > 0:
                afade.append(f"afade=t=out:st={max(0, total - tr['fade_saida']):.3f}:d={tr['fade_saida']:.2f}")
            tail = ",".join(["alimiter=limit=0.95", *afade])
            if len(mix) > 1:
                graph.append("".join(mix) + f"amix=inputs={len(mix)}:duration=first:normalize=0,{tail}[aout]")
            else:
                graph.append(f"{mix[0]}{tail}[aout]")

        maps = ["-map", "[vout]"] + (["-map", "[aout]"] if mix else [])
        _run_ffmpeg(inputs, ";".join(graph), maps, job.out, job.vcfg, tmp,
                    extra=["-t", f"{total:.3f}"])

    return {"duracao": total, "segmentos": segs, "impactos": hits_out,
            "legenda": [list(b) for b in blocks], "resolucao": [fw, fh]}


def _atempo(speed: float) -> str:
    if speed == 1:
        return ""
    parts, s = [], speed
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    parts.append(f"atempo={s:.4f}")
    return "," + ",".join(parts)


def _window(p: dict, info: dict) -> tuple[int, int]:
    """Tamanho do recorte da gravação que a câmera move (pixels da gravação)."""
    w, h = info["width"], info["height"]
    if p["formato"] == "vertical" and p["layout"] == "crop":
        return _even(h * 9 / 16), _even(h)
    if p["formato"] == "vertical" and p["layout"] == "zoom":
        return _even(h * 4 / 5), _even(h)
    return _even(w / 1.15), _even(h / 1.15)  # blur / original: aproxima um pouco e acompanha


def _layout(p: dict, info: dict, inp: str, out: str, camera: bool) -> str:
    w, h = info["width"], info["height"]
    cw, ch = _window(p, info)
    crop = (f"sendcmd=f=camera.cmd,crop@cam={cw}:{ch}:{(w - cw) // 2}:{(h - ch) // 2}," if camera
            else f"crop={cw}:{ch}:{(w - cw) // 2}:{(h - ch) // 2},")
    if p["formato"] == "original":
        ow, oh = _even(w), _even(h)
        return f"{inp}{crop if camera else ''}scale={ow}:{oh},setsar=1{out}"
    layout = p["layout"]
    if layout == "crop":
        return f"{inp}{crop}scale={V_W}:{V_H},setsar=1{out}"
    fg = f"{crop}scale={V_W}:-2" if (layout == "zoom" or camera) else f"scale={V_W}:-2"
    return (f"{inp}split[la][lb];[la]{_BLUR_BG}[lbg];[lb]{fg}[lfg];"
            f"[lbg][lfg]overlay=(W-w)/2:(H-h)/2,setsar=1{out}")


def _camera_commands(file: Path, job: Job, segs: list, window: tuple[int, int]) -> None:
    """Trajetória da câmera (tempo da gravação) -> comandos do crop no tempo de saída."""
    w, h = job.info["width"], job.info["height"]
    cw, ch = window
    lines = []
    for t, cx, cy in job.camera:
        o = to_out(segs, t - job.start)
        if o is None:
            continue
        x = min(max(cx * w - cw / 2, 0), w - cw)
        y = min(max(cy * h - ch / 2, 0), h - ch)
        lines.append(f"{o:.3f} crop@cam x {int(x)}, crop@cam y {int(y)};")
    file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _highlight_filters(p: dict, hits: list[dict], fw: int, fh: int) -> list[str]:
    d = p["destaque"]
    k = d["intensidade"]
    chain = []
    if d["zoom"] != "nenhum" and hits:
        if d["zoom"] == "punch":
            amount, rise, hold, decay = 0.16 * k, 0.12, 0.0, 0.5
        else:
            amount, rise, hold, decay = 0.09 * k, 0.4, 0.4, 1.2
        envs = [f"clip((t-{h['out']:.3f})/{rise},0,1)*(1-clip((t-{h['out'] + rise + hold:.3f})/{decay},0,1))"
                for h in hits]
        z = f"(1+{amount:.4f}*clip({'+'.join(envs)},0,1))"
        chain.append(f"scale=w='trunc({fw}*{z}/2)*2':h='trunc({fh}*{z}/2)*2':eval=frame")
        if d["tremor"] and d["zoom"] == "punch":
            shake = "+".join(f"between(t,{h['out']:.3f},{h['out'] + 0.35:.3f})" for h in hits)
            chain.append(f"crop={fw}:{fh}:x='(iw-ow)/2*(1+0.85*sin(t*97)*clip({shake},0,1))'"
                         f":y='(ih-oh)/2*(1+0.85*cos(t*83)*clip({shake},0,1))'")
        else:
            chain.append(f"crop={fw}:{fh}")
    if d["flash"]:
        strength = min(0.9, 0.85 * k)
        for h in hits:
            a, b, c = h["out"], h["out"] + 0.05, h["out"] + 0.11
            chain.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=white@{strength:.2f}:t=fill:enable='between(t,{a:.3f},{b:.3f})'")
            chain.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=white@{strength / 2:.2f}:t=fill:enable='between(t,{b:.3f},{c:.3f})'")
    return chain


def _run_ffmpeg(inputs: list[str], graph: str, maps: list[str], out: Path, vcfg: dict, cwd: Path,
                extra: list[str] | None = None) -> None:
    script = cwd / "grafo.txt"  # o grafo pode ficar longo demais para a linha de comando do Windows
    script.write_text(graph, encoding="utf-8")

    def run(encoder_args: list[str]) -> subprocess.CompletedProcess:
        cmd = [video._tool("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error", *inputs,
               "-/filter_complex", script.name, *maps, *encoder_args, "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "192k", *(extra or []), "-movflags", "+faststart", str(out.resolve())]
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")

    result = run(video._encoder_args(vcfg))
    if result.returncode != 0 and vcfg["encoder"].endswith("_nvenc"):
        reason = result.stderr.strip().splitlines()[:1] or ["?"]
        print(f"  ! NVENC falhou ({reason[0]}). Gerando com libx264 (CPU).")
        result = run(video._encoder_args({**vcfg, "encoder": "libx264"}))
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg falhou ao gerar {out.name}:\n{result.stderr[-2500:]}")


# --- Cru e compilado -------------------------------------------------------------------------

def render_raw(src: Path, start: float, end: float, out: Path, vcfg: dict) -> None:
    """O trecho como foi gravado: mesma resolução, todas as faixas de áudio (jogo e mic
    separados ajudam no CapCut), corte preciso no quadro."""
    with tempfile.TemporaryDirectory() as tmp:
        inputs = ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(src.resolve())]
        _run_ffmpeg(inputs, "[0:v]null[v]", ["-map", "[v]", "-map", "0:a?"], out, vcfg, Path(tmp))


def render_compilation(parts: list[Path], out: Path, vcfg: dict, transition: float) -> float:
    """Junta os trechos já renderizados (mesma resolução) com uma transição curta."""
    durations = [video.probe(p)["duration"] for p in parts]
    with tempfile.TemporaryDirectory() as tmp:
        inputs = []
        for p in parts:
            inputs += ["-i", str(p.resolve())]
        if len(parts) == 1:
            shutil.copy(parts[0], out)
            return durations[0]
        t = min(transition, *(d / 3 for d in durations)) if transition > 0 else 0
        graph = []
        if t > 0:
            v, a, offset = "[0:v]", "[0:a]", 0.0
            for i in range(1, len(parts)):
                offset += durations[i - 1] - t
                graph.append(f"{v}[{i}:v]xfade=transition=fade:duration={t:.3f}:offset={offset:.3f}[x{i}]")
                graph.append(f"{a}[{i}:a]acrossfade=d={t:.3f}[y{i}]")
                v, a = f"[x{i}]", f"[y{i}]"
            graph.append(f"{v}null[v]")
            graph.append(f"{a}anull[a]")
            total = sum(durations) - t * (len(parts) - 1)
        else:
            graph.append("".join(f"[{i}:v][{i}:a]" for i in range(len(parts))) + f"concat=n={len(parts)}:v=1:a=1[v][a]")
            total = sum(durations)
        _run_ffmpeg(inputs, ";".join(graph), ["-map", "[v]", "-map", "[a]"], out, vcfg, Path(tmp))
    return total
