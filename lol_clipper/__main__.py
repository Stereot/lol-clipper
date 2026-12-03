import argparse
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from . import video
from .config import load_config, output_dir, recordings_dir


def cmd_cortar(cfg: dict, args) -> None:
    from .process import mark_done, pending_videos, process_video
    from .riot import RiotError
    from .sync import parse_manual

    manual = None
    if args.sincronia:
        try:
            manual = parse_manual(args.sincronia)
        except ValueError as e:
            sys.exit(f"--sincronia: {e}")

    videos = [Path(v) for v in args.videos] or pending_videos(cfg, args.refazer)
    if not videos:
        print(f"Nenhuma gravação nova em {recordings_dir(cfg)}.")
        return
    layouts = list(video.LAYOUTS) if args.todos_layouts else ([args.layout] if args.layout else None)

    for src in videos:
        if not src.is_file():
            print(f"[x] Arquivo não encontrado: {src}")
            continue
        try:
            outputs = process_video(cfg, src, match_id=args.partida, player=args.jogador,
                                    everyone=args.todos, manual_sync=manual, layouts=layouts,
                                    subtitles=not args.sem_legenda)
        except RiotError as e:  # chave vencida, sem internet...: nada adianta seguir
            sys.exit(f"[x] {e}")
        except (RuntimeError, subprocess.CalledProcessError) as e:
            print(f"[x] Erro ao processar {src.name}: {e}")
            continue
        mark_done(cfg, src, outputs)


def cmd_partidas(cfg: dict, args) -> None:
    from .riot import Riot, RiotError, game_window, participant

    account = args.jogador or next(iter(cfg["riot"]["contas"]), None)
    if not account:
        sys.exit('Informe a conta com --jogador "Nome#TAG" ou preencha [riot] contas no config.toml.')
    riot = Riot(cfg, output_dir(cfg) / "riot")
    try:
        puuid = riot.puuid(account)
        print(f"Últimas partidas de {account}:")
        for match_id in riot.match_ids(puuid, count=args.quantidade):
            match = riot.match(match_id)
            p = participant(match, puuid) or {}
            start, end = game_window(match)
            print(f"  {match_id:16s} {datetime.fromtimestamp(start):%d/%m %H:%M}  "
                  f"{match['info'].get('gameMode', '?'):8s} {(end - start) / 60:4.0f} min  "
                  f"{p.get('championName', '?'):12s} {p.get('kills', 0)}/{p.get('deaths', 0)}/{p.get('assists', 0)}  "
                  f"{'Vitória' if p.get('win') else 'Derrota'}")
    except RiotError as e:
        sys.exit(f"[x] {e}")


def cmd_verificar(cfg: dict, args) -> None:
    ok = True
    try:
        ffmpeg = video._tool("ffmpeg")
        video._tool("ffprobe")
        encoders = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True,
                                  text=True, encoding="utf-8", errors="replace").stdout
        nvenc = "h264_nvenc" in encoders
        print(f"[ok] ffmpeg/ffprobe ({'com' if nvenc else 'SEM'} NVENC)")
    except RuntimeError as e:
        ok = False
        print(f"[x] {e}")

    from .sync import _ocr_engine
    engine = _ocr_engine()
    if engine:
        print(f"[ok] OCR do Windows ({engine.recognizer_language.language_tag}) para ler o relógio do jogo")
    else:
        print("[--] OCR do Windows indisponível: a sincronia vai depender do horário do arquivo")

    from .subtitles import _add_cuda_dlls
    _add_cuda_dlls()
    import ctranslate2
    gpus = ctranslate2.get_cuda_device_count()
    print(f"[ok] Whisper na GPU ({gpus} placa CUDA)" if gpus else "[--] Whisper vai rodar na CPU")

    from .riot import Riot, RiotError
    riot = Riot(cfg, output_dir(cfg) / "riot")
    accounts = cfg["riot"]["contas"]
    if not cfg["riot"]["api_key"]:
        ok = False
        print("[x] Falta a chave da API da Riot ([riot] api_key no config.toml ou RIOT_API_KEY)")
    elif not accounts:
        ok = False
        print('[x] Nenhuma conta em [riot] contas no config.toml (ex.: contas = ["Nome#BR1"])')
    else:
        try:
            riot.match_ids(riot.puuid(accounts[0]), count=1)  # testa a chave de verdade
            print(f"[ok] API da Riot respondendo; contas: {', '.join(accounts)}")
            for account in accounts[1:]:
                riot.puuid(account)
        except RiotError as e:
            ok = False
            print(f"[x] {e}")

    folder = recordings_dir(cfg)
    if folder.is_dir():
        from .process import pending_videos
        print(f"[ok] Gravações em {folder} ({len(pending_videos(cfg))} ainda não processadas)")
    else:
        ok = False
        print(f"[x] Pasta de gravações não existe: {folder}")
    print(f"[ok] Cortes vão para: {output_dir(cfg) / 'cortes'}")
    sys.exit(0 if ok else 1)


def cmd_painel(cfg: dict, args) -> None:
    from .painel import run
    try:
        run(port=args.porta, lan=args.rede, open_browser=not args.sem_navegador, config=args.config)
    except KeyboardInterrupt:
        pass


def cmd_testar_layout(cfg: dict, args) -> None:
    """Gera o mesmo trecho nos 3 layouts para comparar no celular."""
    src = Path(args.video)
    info = video.probe(src)
    out_dir = output_dir(cfg) / "teste-layout"
    out_dir.mkdir(exist_ok=True)
    scfg = cfg["subtitles"]

    with tempfile.TemporaryDirectory() as tmp:
        from .subtitles import blocks_from_words, build_ass
        words = []
        if not args.sem_voz and 1 <= scfg["mic_track"] <= info["audio_tracks"]:
            from .subtitles import Transcriber
            words = Transcriber(scfg).words(
                video.extract_audio(src, args.inicio, args.duracao, scfg["mic_track"] - 1))
        from .effects import from_config
        fx = from_config(cfg)
        ass = Path(tmp) / "legenda.ass"
        build_ass(ass, args.duracao, "TESTE DE LAYOUT",
                  blocks_from_words(words, scfg["words_per_line"], args.duracao), fx)

        for layout in video.LAYOUTS:
            out = out_dir / f"{src.stem}_{layout}.mp4"
            print(f"  gerando {out.name}...")
            video.render_clip(src, args.inicio, args.duracao, out, layout, cfg["video"], 0, ass,
                              efeitos=fx, impact_at=args.duracao / 2)
    print(f"Pronto: {out_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="lol_clipper", description="Cortes automáticos de partidas de LoL")
    parser.add_argument("--config", help="caminho do config.toml")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("cortar", help="gera os cortes de vídeos de partidas já gravados")
    p.add_argument("videos", nargs="*", help="vídeos (sem nenhum: os novos da pasta de gravações)")
    p.add_argument("--partida", help="ID da partida (ex.: BR1_3012345678), para replays e vídeos antigos")
    p.add_argument("--jogador", help='foca nesta conta ("Nome#TAG") em vez das do config.toml')
    p.add_argument("--todos", action="store_true", help="lances de todos os jogadores, não só de uma conta")
    p.add_argument("--sincronia", help='acerta o tempo na mão: "VIDEO=JOGO", ex. "1:05=26:05"')
    p.add_argument("--layout", choices=list(video.LAYOUTS))
    p.add_argument("--todos-layouts", action="store_true", help="gera cada corte nos 3 layouts")
    p.add_argument("--sem-legenda", action="store_true")
    p.add_argument("--refazer", action="store_true", help="reprocessa gravações já processadas")
    p.set_defaults(fn=cmd_cortar)

    p = sub.add_parser("partidas", help="lista as últimas partidas de uma conta (para achar o ID)")
    p.add_argument("--jogador", help='conta "Nome#TAG" (padrão: a primeira do config.toml)')
    p.add_argument("--quantidade", type=int, default=10)
    p.set_defaults(fn=cmd_partidas)

    sub.add_parser("verificar", help="testa ffmpeg, OCR, GPU, a API da Riot e as pastas").set_defaults(fn=cmd_verificar)

    p = sub.add_parser("painel", help="abre o painel no navegador (cortes, editor, gravações)")
    p.add_argument("--porta", type=int, default=8777)
    p.add_argument("--rede", action="store_true", help="deixa abrir pelo celular na mesma rede Wi-Fi")
    p.add_argument("--sem-navegador", action="store_true", help="não abre o navegador sozinho")
    p.set_defaults(fn=cmd_painel)

    p = sub.add_parser("testar-layout", help="gera um trecho de um vídeo nos 3 layouts")
    p.add_argument("video")
    p.add_argument("--inicio", type=float, default=60, help="segundo inicial (padrão 60)")
    p.add_argument("--duracao", type=float, default=15)
    p.add_argument("--sem-voz", action="store_true", help="não transcreve a fala")
    p.set_defaults(fn=cmd_testar_layout)

    args = parser.parse_args()
    args.fn(load_config(args.config), args)


if __name__ == "__main__":
    main()
