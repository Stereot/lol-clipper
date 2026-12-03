"""Painel web local: `python -m lol_clipper painel` abre no navegador.

Tudo roda neste PC (os vídeos, a GPU e o Whisper estão aqui); o navegador só mostra.
"""

import contextlib
import gc
import io
import itertools
import json
import os
import queue
import re
import sys
import threading
import time
import tomllib
import traceback
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import effects, library, sons, video
from .config import CONFIG_PATH, load_config, output_dir, recordings_dir

WEB = Path(__file__).resolve().parent / "web"
for _name in ("impacto", "whoosh"):  # gera os .wav na primeira vez (a prévia toca os mesmos)
    sons.path(_name)
_config_path: Path = CONFIG_PATH  # --config troca (ex.: um painel de teste com outra pasta)


def _cfg() -> dict:
    return load_config(_config_path)


# --- Fila de tarefas -----------------------------------------------------------------------

class _JobOutput(io.TextIOBase):
    """Recebe os print() da tarefa: guarda no log dela e também mostra no terminal."""

    _step = re.compile(r"\[(\d+)/(\d+)\]")

    def __init__(self, job: dict):
        self.job = job
        self.buffer_line = ""

    def write(self, text: str) -> int:
        sys.__stdout__.write(text)
        self.buffer_line += text
        while "\n" in self.buffer_line:
            line, self.buffer_line = self.buffer_line.split("\n", 1)
            self._line(line.rstrip())
        return len(text)

    def _line(self, line: str) -> None:
        if not line.strip():
            return
        job = self.job
        job["log"].append(line)
        del job["log"][:-300]
        job["etapa"] = line.strip()
        if m := self._step.search(line):
            done, total = int(m[1]) - 1, int(m[2])
            k, n = job.get("video_atual", (0, 1))
            job["progresso"] = (k + done / total) / n


class Jobs:
    def __init__(self):
        self.queue: queue.Queue = queue.Queue()
        self.items: dict[int, dict] = {}
        self.ids = itertools.count(1)
        threading.Thread(target=self._worker, daemon=True, name="tarefas").start()

    def add(self, kind: str, title: str, fn) -> dict:
        job = {"id": next(self.ids), "tipo": kind, "titulo": title, "status": "fila", "progresso": 0.0,
               "etapa": "Na fila", "log": [], "criado": time.time(), "terminado": None, "resultado": None}
        self.items[job["id"]] = job
        self.queue.put((job, fn))
        return job

    def list(self) -> list[dict]:
        jobs = sorted(self.items.values(), key=lambda j: j["id"], reverse=True)[:30]
        return [{**j, "log": j["log"][-120:]} for j in jobs]

    def _worker(self) -> None:
        while True:
            job, fn = self.queue.get()
            job["status"] = "rodando"
            job["etapa"] = "Começando..."
            with contextlib.redirect_stdout(_JobOutput(job)):
                try:
                    job["resultado"] = fn(job)
                    job["status"] = "ok"
                    job["progresso"] = 1.0
                except BaseException as e:  # noqa: BLE001 (SystemExit do config inválido também)
                    message = (str(e) or e.__class__.__name__).removeprefix("[x] ")
                    print(f"[x] {message}")  # vai para o log da tarefa
                    job["status"] = "erro"
                    job["etapa"] = message
                    traceback.print_exc(file=sys.__stderr__)
            job["terminado"] = time.time()
            if self.queue.empty():
                _release_gpu()


def _release_gpu() -> None:
    """Fila vazia: tira o Whisper da VRAM (você pode querer jogar enquanto o painel está aberto)."""
    from . import process
    if process._transcriber is not None:
        process._transcriber = None
        gc.collect()


def _get_transcriber():
    from . import process
    return process._get_transcriber(_cfg()["subtitles"])


jobs = Jobs()


# --- Configuração --------------------------------------------------------------------------

def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)  # string JSON também é string TOML válida


def _save_user_config(changes: dict[str, dict]) -> None:
    current = {}
    if _config_path.exists():
        with contextlib.suppress(tomllib.TOMLDecodeError):
            current = tomllib.loads(_config_path.read_text(encoding="utf-8"))
    for section, values in changes.items():
        current.setdefault(section, {}).update(values)
    lines = ["# Gerado pelo painel do lol-clipper. Só tem o que muda em relação ao config.example.toml.", ""]
    for section, values in current.items():
        if isinstance(values, dict) and values:
            lines.append(f"[{section}]")
            lines += [f"{k} = {_toml_value(v)}" for k, v in values.items()]
            lines.append("")
    _config_path.write_text("\n".join(lines), encoding="utf-8")


def _config_view(cfg: dict) -> dict:
    from . import presets, studio
    c, s = cfg["clips"], cfg["subtitles"]
    return {
        "chave": bool(cfg["riot"]["api_key"] or cfg["riot"].get("simulada")),
        "contas": cfg["riot"]["contas"],
        "min_score": c["min_score"], "pre_seconds": c["pre_seconds"], "post_seconds": c["post_seconds"],
        "merge_gap": c["merge_gap"],
        "fala": s["voice"], "fps_vertical": int(cfg["video"].get("fps_vertical", 30)),
        "preset_padrao": cfg.get("estudio", {}).get("preset", presets.DEFAULT),
        "presets": [{"id": k, "nome": v["nome"]} for k, v in presets.all_presets(cfg).items()],
        "pastas": {"gravacoes": str(recordings_dir(cfg)), "cortes": str(library.cortes_dir(cfg)),
                   "musicas": studio.music_list(cfg)["pasta"]},
    }


# --- Rotas ---------------------------------------------------------------------------------

def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"erro": message}, status_code=status)


async def resumo(request: Request):
    def build():
        cfg = _cfg()
        clips = library.list_clips(cfg)
        return {
            "cortes": len(clips),
            "chave": bool(cfg["riot"]["api_key"] or cfg["riot"].get("simulada")),
            "contas": cfg["riot"]["contas"],
        }
    return JSONResponse(await run_in_threadpool(build))


async def cortes(request: Request):
    return JSONResponse(await run_in_threadpool(lambda: library.list_clips(_cfg())))


async def corte(request: Request):
    folder, index = request.path_params["pasta"], request.path_params["indice"]
    try:
        clip = await run_in_threadpool(library.get_clip, _cfg(), folder, index)
    except KeyError as e:
        return _error(str(e), 404)
    if request.method == "DELETE":
        await run_in_threadpool(library.delete_clip, _cfg(), folder, index)
        return JSONResponse({"ok": True})
    return JSONResponse(clip)


async def gerar_post(request: Request):
    folder, index = request.path_params["pasta"], request.path_params["indice"]
    job = jobs.add("post", "Post do corte", lambda job: library.write_post(_cfg(), folder, index))
    return JSONResponse({"tarefa": job["id"]})


async def gravacoes(request: Request):
    from . import studio
    return JSONResponse(await run_in_threadpool(lambda: studio.recordings(_cfg())))


# --- Estúdio -------------------------------------------------------------------------------

def _prepare_if_needed(cfg: dict, project: dict) -> int | None:
    """Põe na fila o preparo da mídia (proxy, miniaturas, onda) se ainda faltar algo."""
    from . import studio
    meta = studio.view(cfg, project["id"])["midia"]
    if meta.get("proxy") and meta.get("miniaturas") and ("onda" in meta or not project["faixas_audio"]):
        return None
    running = [j for j in jobs.items.values() if j["tipo"] == "preparar" and j.get("projeto") == project["id"]
               and j["status"] in ("fila", "rodando")]
    if running:
        return running[0]["id"]
    job = jobs.add("preparar", f"Preparar {project['nome']}", lambda job: studio.prepare(_cfg(), project["id"]))
    job["projeto"] = project["id"]
    return job["id"]


async def estudio_abrir(request: Request):
    """Abre (ou cria) o projeto de uma gravação: {gravacao: nome na pasta} ou {caminho}."""
    from . import studio
    body = await request.json()
    cfg = _cfg()
    if body.get("caminho"):
        if not _is_local(request):
            return _error("só dá para abrir arquivos de outras pastas acessando do próprio PC", 403)
        src = Path(str(body["caminho"]))
    else:
        folder = recordings_dir(cfg).resolve()
        src = (folder / Path(str(body.get("gravacao", ""))).name).resolve()
        if src.parent != folder:
            return _error("nome inválido")
    try:
        project = await run_in_threadpool(studio.open_video, cfg, src)
    except KeyError as e:
        return _error(str(e), 404)
    await run_in_threadpool(_prepare_if_needed, cfg, project)
    return JSONResponse({"id": project["id"]})


async def estudio_lista(request: Request):
    from . import studio
    return JSONResponse(await run_in_threadpool(lambda: studio.list_projects(_cfg())))


async def estudio(request: Request):
    from . import studio
    pid = request.path_params["id"]
    cfg = _cfg()
    try:
        if request.method == "PUT":
            body = await request.json()
            await run_in_threadpool(studio.update, cfg, pid, body)
            return JSONResponse({"ok": True})
        view = await run_in_threadpool(studio.view, cfg, pid)
    except KeyError as e:
        return _error(str(e), 404)
    if view["existe"]:
        view["preparando"] = await run_in_threadpool(_prepare_if_needed, cfg, view)
    return JSONResponse(view)


async def estudio_lances(request: Request):
    from . import studio
    pid = request.path_params["id"]
    opts = await request.json()
    try:
        project = await run_in_threadpool(studio.load, _cfg(), pid)
    except KeyError as e:
        return _error(str(e), 404)
    job = jobs.add("lances", f"Buscar lances · {project['nome']}", lambda job: studio.find(_cfg(), pid, opts))
    job["projeto"] = pid
    return JSONResponse({"tarefa": job["id"]})


async def estudio_plano(request: Request):
    from . import studio
    try:
        result = await run_in_threadpool(studio.plan, _cfg(), request.path_params["id"], await request.json())
    except KeyError as e:
        return _error(str(e), 404)
    return JSONResponse(result)


async def estudio_exportar(request: Request):
    from . import studio
    pid = request.path_params["id"]
    body = await request.json()
    mode = body.get("modo") if body.get("modo") in ("preset", "cru", "compilado") else "preset"
    ids = [str(i) for i in body.get("trechos") or []]
    try:
        project = await run_in_threadpool(studio.load, _cfg(), pid)
    except KeyError as e:
        return _error(str(e), 404)
    n = len(ids) or len(project["trechos"])
    title = {"preset": f"Exportar {n} trecho(s)", "cru": f"Exportar {n} trecho(s) original",
             "compilado": f"Compilado de {n} trecho(s)"}[mode]
    job = jobs.add("exportar", title, lambda job: studio.export(_cfg(), pid, ids, mode, _get_transcriber))
    job["projeto"] = pid
    return JSONResponse({"tarefa": job["id"]})


async def presets_route(request: Request):
    from . import presets
    cfg = _cfg()
    if request.method == "POST":
        body = await request.json()
        try:
            pid = await run_in_threadpool(presets.save_user, cfg, str(body.get("nome") or ""),
                                          presets.resolve(cfg, body.get("base"), body.get("ajustes")))
        except (TypeError, ValueError) as e:
            return _error(str(e))
        return JSONResponse({"id": pid, "presets": presets.all_presets(cfg)})
    if request.method == "DELETE":
        try:
            await run_in_threadpool(presets.delete_user, cfg, request.query_params.get("id", ""))
        except KeyError as e:
            return _error(str(e))
    return JSONResponse({"presets": presets.all_presets(cfg), "padrao": cfg.get("estudio", {}).get("preset", presets.DEFAULT)})


async def musicas(request: Request):
    from . import studio
    return JSONResponse(await run_in_threadpool(studio.music_list, _cfg()))


async def media_musica(request: Request):
    from . import studio
    cfg = _cfg()
    folder = Path(studio.music_list(cfg)["pasta"])
    path = folder / Path(request.path_params["nome"]).name
    if not path.is_file():
        return _error("música não encontrada", 404)
    return FileResponse(path)


async def media_estudio(request: Request):
    from . import studio
    name = request.path_params["arquivo"]
    try:
        path = await run_in_threadpool(studio.media_path, _cfg(), request.path_params["id"], name)
    except KeyError:
        return _error("arquivo não encontrado", 404)
    kind = "image/jpeg" if name.endswith(".jpg") else "video/mp4"
    return FileResponse(path, media_type=kind)


def _is_local(request: Request) -> bool:
    return bool(request.client) and request.client.host in ("127.0.0.1", "::1", "localhost")


_PICKER = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
$owner = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true; ShowInTaskbar = $false; Opacity = 0 }
$owner.Show(); $owner.Activate()
$dlg = New-Object System.Windows.Forms.OpenFileDialog
$dlg.Title = 'Escolha a gravação da partida'
$dlg.Filter = 'Vídeos (*.mkv, *.mp4, *.mov, *.flv, *.ts)|*.mkv;*.mp4;*.mov;*.flv;*.ts'
$dlg.Multiselect = $true
$result = $dlg.ShowDialog($owner)
$owner.Close()
if ($result -eq 'OK') { ConvertTo-Json -InputObject @($dlg.FileNames) -Compress } else { '[]' }
"""


async def escolher(request: Request):
    """Abre o seletor de arquivos do Windows (à frente do navegador) e devolve os caminhos."""
    import subprocess
    if not _is_local(request):
        return _error("o seletor de arquivos só abre no próprio PC", 403)

    def pick() -> list[str]:
        run = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", _PICKER],
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = run.stdout.strip().lstrip("﻿")
        return json.loads(out) if out.startswith("[") else []
    return JSONResponse({"caminhos": await run_in_threadpool(pick)})


async def enviar(request: Request):
    """Recebe um vídeo arrastado para o navegador e salva na pasta de gravações."""
    from .process import VIDEO_EXTS

    name = Path(request.query_params.get("nome", "")).name
    if Path(name).suffix.lower() not in VIDEO_EXTS:
        return _error("formato não suportado (use .mkv, .mp4, .mov, .flv ou .ts)")
    folder = recordings_dir(_cfg())
    dest = folder / name
    for n in itertools.count(2):
        if not dest.exists():
            break
        dest = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
    partial = dest.with_name(dest.name + ".parcial")
    try:
        with open(partial, "wb") as f:
            async for chunk in request.stream():
                f.write(chunk)
        partial.replace(dest)
    finally:
        partial.unlink(missing_ok=True)
    # Mantém a data do arquivo original: é uma das pistas do horário da gravação.
    if modified := request.query_params.get("modificado"):
        with contextlib.suppress(ValueError, OSError):
            os.utime(dest, (float(modified), float(modified)))
    return JSONResponse({"nome": dest.name})


async def tarefas(request: Request):
    return JSONResponse(jobs.list())


async def config_route(request: Request):
    if request.method == "GET":
        try:
            return JSONResponse(_config_view(_cfg()))
        except SystemExit as e:
            return _error(str(e), 500)
    from . import presets
    body = await request.json()
    riot, clips, subs, vid, est = {}, {}, {}, {}, {}
    if key := str(body.get("chave") or "").strip():
        if not key.startswith("RGAPI-"):
            return _error("A chave da Riot começa com RGAPI-.")
        riot["api_key"] = key
    if "contas" in body:
        contas = [str(c).strip() for c in body["contas"] if str(c).strip()]
        if bad := [c for c in contas if "#" not in c]:
            return _error(f'Conta sem a TAG: {bad[0]} (use o formato "Nome#TAG").')
        riot["contas"] = contas
    for key in ("min_score", "pre_seconds", "post_seconds", "merge_gap"):
        if key in body:
            clips[key] = int(body[key])
    if "fala" in body:
        subs["voice"] = bool(body["fala"])
    if body.get("fps_vertical") in (30, 60):
        vid["fps_vertical"] = body["fps_vertical"]
    if body.get("preset_padrao") in presets.all_presets(_cfg()):
        est["preset"] = body["preset_padrao"]
    await run_in_threadpool(_save_user_config, {"riot": riot, "clips": clips, "subtitles": subs,
                                                "video": vid, "estudio": est})
    return JSONResponse(_config_view(_cfg()))


async def status(request: Request):
    def check():
        import subprocess
        out = []
        try:
            enc = subprocess.run([video._tool("ffmpeg"), "-hide_banner", "-encoders"], capture_output=True,
                                 text=True, encoding="utf-8", errors="replace").stdout
            out.append({"item": "ffmpeg", "ok": True, "info": "com NVENC (GPU)" if "h264_nvenc" in enc else "sem NVENC"})
        except RuntimeError as e:
            out.append({"item": "ffmpeg", "ok": False, "info": str(e)})
        from .sync import _ocr_engine
        engine = _ocr_engine()
        out.append({"item": "OCR do relógio", "ok": bool(engine),
                    "info": engine.recognizer_language.language_tag if engine else "indisponível"})
        from .subtitles import _add_cuda_dlls
        _add_cuda_dlls()
        import ctranslate2
        gpus = ctranslate2.get_cuda_device_count()
        out.append({"item": "Whisper", "ok": True, "info": "na GPU" if gpus else "na CPU"})
        from .riot import Riot, RiotError
        cfg = _cfg()
        riot = Riot(cfg, output_dir(cfg) / "riot")
        try:
            if not cfg["riot"]["contas"]:
                raise RiotError("nenhuma conta configurada")
            riot.match_ids(riot.puuid(cfg["riot"]["contas"][0]), count=1)
            out.append({"item": "API da Riot", "ok": True, "info": "chave válida"})
        except RiotError as e:
            out.append({"item": "API da Riot", "ok": False, "info": str(e)})
        from .post import provider
        kind, label = provider(cfg)
        if kind == "claude-code":
            label += " · precisa ter feito login nele uma vez (/login)"
        out.append({"item": "Post dos cortes", "ok": kind != "modelo", "info": label})
        return out
    return JSONResponse(await run_in_threadpool(check))


async def abrir(request: Request):
    """Abre uma pasta no Explorer deste PC (só para quem acessa do próprio PC)."""
    if not _is_local(request):
        return _error("só dá para abrir pastas acessando do próprio PC", 403)
    body = await request.json()
    cfg = _cfg()
    from . import studio
    target = {"gravacoes": recordings_dir(cfg), "cortes": library.cortes_dir(cfg),
              "musicas": Path(studio.music_list(cfg)["pasta"])}.get(body.get("alvo"))
    if body.get("pasta"):
        target = library._safe_folder(cfg, body["pasta"])
    if not target or not Path(target).exists():
        return _error("pasta não encontrada", 404)
    os.startfile(target)  # noqa: S606 (Windows)
    return JSONResponse({"ok": True})


async def media_corte(request: Request):
    try:
        path = library.clip_file(_cfg(), request.path_params["pasta"], request.path_params["arquivo"])
    except KeyError:
        return _error("arquivo não encontrado", 404)
    return FileResponse(path, media_type="video/mp4")


async def media_miniatura(request: Request):
    try:
        path = await run_in_threadpool(library.thumbnail, _cfg(), request.path_params["pasta"],
                                       request.path_params["indice"])
    except Exception:  # noqa: BLE001 (miniatura é enfeite: se falhar, o card fica sem)
        return _error("sem miniatura", 404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


class _Revalidate:
    """HTML/JS/CSS do painel sempre conferidos (ETag): depois de uma atualização o navegador
    não fica com a versão velha guardada. Vídeos e miniaturas mantêm o cache normal."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith("/media/"):
            return await self.app(scope, receive, send)

        async def send_with_header(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).append((b"cache-control", b"no-cache"))
            await send(message)
        await self.app(scope, receive, send_with_header)


app = Starlette(middleware=[Middleware(_Revalidate)], routes=[
    Route("/api/resumo", resumo),
    Route("/api/cortes", cortes),
    Route("/api/cortes/{pasta}/{indice:int}", corte, methods=["GET", "DELETE"]),
    Route("/api/cortes/{pasta}/{indice:int}/post", gerar_post, methods=["POST"]),
    Route("/api/gravacoes", gravacoes),
    Route("/api/gravacoes/enviar", enviar, methods=["PUT"]),
    Route("/api/estudio", estudio_lista),
    Route("/api/estudio/abrir", estudio_abrir, methods=["POST"]),
    Route("/api/estudio/{id}", estudio, methods=["GET", "PUT"]),
    Route("/api/estudio/{id}/lances", estudio_lances, methods=["POST"]),
    Route("/api/estudio/{id}/plano", estudio_plano, methods=["POST"]),
    Route("/api/estudio/{id}/exportar", estudio_exportar, methods=["POST"]),
    Route("/api/presets", presets_route, methods=["GET", "POST", "DELETE"]),
    Route("/api/musicas", musicas),
    Route("/api/escolher", escolher, methods=["POST"]),
    Route("/api/tarefas", tarefas),
    Route("/api/config", config_route, methods=["GET", "POST"]),
    Route("/api/status", status),
    Route("/api/abrir", abrir, methods=["POST"]),
    Route("/media/cortes/{pasta}/{arquivo}", media_corte),
    Route("/media/miniaturas/{pasta}/{indice:int}.jpg", media_miniatura),
    Route("/media/estudio/{id}/{arquivo}", media_estudio),
    Route("/media/musicas/{nome}", media_musica),
    Mount("/sons", StaticFiles(directory=sons.FOLDER)),  # efeitos sonoros da prévia
    Mount("/fonts", StaticFiles(directory=effects.FONTS_DIR)),  # as mesmas fontes do render
    Mount("/", StaticFiles(directory=WEB, html=True)),
])


def run(port: int = 8777, lan: bool = False, open_browser: bool = True, config: str | None = None) -> None:
    import socket
    import webbrowser

    import uvicorn

    global _config_path
    if config:
        _config_path = Path(config).resolve()
    host = "0.0.0.0" if lan else "127.0.0.1"
    url = f"http://localhost:{port}"
    with socket.socket() as probe:  # já está ligado? só abre a guia
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            print(f"O painel já está ligado em {url}; abrindo no navegador.")
            if open_browser:
                webbrowser.open(url)
            return
    print(f"Painel do lol-clipper em {url}  (Ctrl+C para fechar)")
    if lan:
        ip = socket.gethostbyname(socket.gethostname())
        print(f"No celular (mesma rede Wi-Fi): http://{ip}:{port}")
        print("  Atenção: qualquer pessoa nessa rede consegue abrir o painel enquanto ele estiver aberto.")
    if open_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    # No Windows, o asyncio registra como erro toda conexão que o navegador corta no meio
    # (vídeo pausado, troca de tela). É normal; não precisa poluir a janela.
    import logging
    logging.getLogger("asyncio").addFilter(
        lambda r: not (r.exc_info and isinstance(r.exc_info[1], ConnectionResetError)))
    uvicorn.run(app, host=host, port=port, log_level="warning")
