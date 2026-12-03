"""Gera o material de teste sem jogo:

- um vídeo sintético 1920x1080 com o relógio do jogo desenhado no canto, como no HUD,
  e 2 faixas de áudio (faixa 2 = só a "voz", em pt-BR);
- uma partida falsa no formato da API da Riot (Match-V5: detalhes + timeline) em teste/riot.

    .venv\\Scripts\\python teste\\gerar_teste.py
"""

import json
import subprocess
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
RIOT = HERE / "riot"
REC = datetime(2026, 10, 2, 20, 15, 0)          # início da gravação (vai no nome, padrão do OBS)
VIDEO = HERE / f"{REC:%Y-%m-%d %H-%M-%S}.mkv"
DURATION = 120
GAME_AT_VIDEO_0 = 1500                          # a gravação começou aos 25:00 de jogo
RIOT_SKEW = 2.3                                 # horário da Riot difere 2,3 s da tela
ME = 3

CHAMPIONS = ["Ornn", "LeeSin", "KaiSa", "Thresh", "Ahri", "Darius", "Viego", "Zed", "Jinx", "Nautilus"]


def make_speech() -> Path:
    wav = HERE / "fala.wav"
    if not wav.exists():
        text = ("Vai, vai, vai! Pega o barão agora. Eu roubei o barão sozinho, que jogada absurda! "
                "Corre pra base que eles estão vindo.")
        ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              f"$s.SelectVoice('Microsoft Maria Desktop'); $s.Rate = 1; $s.SetOutputToWaveFile('{wav}'); "
              f"$s.Speak('{text}'); $s.Dispose()")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    return wav


def make_video() -> None:
    lines = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1920", "PlayResY: 1080", "",
             "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
             "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
             "Alignment, MarginL, MarginR, MarginV, Encoding",
             "Style: Hud,Arial,20,&H00E8E8E8,&H00FFFFFF,&H00201A14,&H00000000,0,0,0,0,100,100,0,0,3,4,0,9,0,12,6,1",
             "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for i in range(DURATION):
        game = GAME_AT_VIDEO_0 + i
        lines.append(f"Dialogue: 0,0:{i // 60:02d}:{i % 60:02d}.00,0:{(i + 1) // 60:02d}:{(i + 1) % 60:02d}.00,"
                     f"Hud,,0,0,0,,9/2/7      214      {game // 60:02d}:{game % 60:02d}")
    (HERE / "relogio.ass").write_text("\n".join(lines) + "\n", encoding="utf-8")

    graph = ("[0:v]ass=relogio.ass[v];"
             "[2:a]aresample=48000,aformat=channel_layouts=stereo,adelay=delays=70000:all=1,"
             f"apad=whole_dur={DURATION},atrim=0:{DURATION},asplit[m1][m2];"
             "[1:a]aformat=channel_layouts=stereo,volume=0.12[g];[g][m1]amix=inputs=2:duration=first:normalize=0[t1]")
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"testsrc=size=1920x1080:rate=60:duration={DURATION}",
        "-f", "lavfi", "-i", f"sine=frequency=220:duration={DURATION}:sample_rate=48000",
        "-i", make_speech().name, "-filter_complex", graph,
        "-map", "[v]", "-map", "[t1]", "-map", "[m2]",
        "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-c:a", "aac", "-b:a", "160k",
        VIDEO.name,
    ], cwd=HERE, check=True)
    (HERE / "relogio.ass").unlink()


def participants(win_team: int, me_champion: str, steals: int) -> list[dict]:
    out = []
    for pid in range(1, 11):
        team = 100 if pid <= 5 else 200
        p = {"participantId": pid, "puuid": f"puuid-{pid}", "teamId": team, "win": team == win_team,
             "championName": CHAMPIONS[pid - 1], "riotIdGameName": f"Jogador{pid}", "riotIdTagline": "BR1",
             "kills": 0, "deaths": 0, "assists": 0, "challenges": {"epicMonsterSteals": 0}}
        if pid == ME:
            p.update(puuid="puuid-jogador-teste", championName=me_champion, riotIdGameName="Jogador Teste",
                     kills=9, deaths=2, assists=7, challenges={"epicMonsterSteals": steals})
        out.append(p)
    return out


def match(match_id: str, start: float, duration: int, me_champion: str, win_team: int, steals: int) -> dict:
    parts = participants(win_team, me_champion, steals)
    return {
        "metadata": {"matchId": match_id, "participants": [p["puuid"] for p in parts]},
        "info": {"gameCreation": int((start - 60) * 1000), "gameStartTimestamp": int(start * 1000),
                 "gameEndTimestamp": int((start + duration) * 1000), "gameDuration": duration,
                 "gameMode": "CLASSIC", "queueId": 420, "participants": parts},
    }


def kill(t, killer, victim, assists=()):
    return {"type": "CHAMPION_KILL", "timestamp": t, "killerId": killer, "victimId": victim,
            "assistingParticipantIds": list(assists)}


def special(t, killer, kind, length=None):
    ev = {"type": "CHAMPION_SPECIAL_KILL", "timestamp": t, "killerId": killer, "killType": kind}
    if length:
        ev["multiKillLength"] = length
    return ev


def monster(t, killer, kind, sub=None, assists=()):
    ev = {"type": "ELITE_MONSTER_KILL", "timestamp": t, "killerId": killer,
          "killerTeamId": 100 if killer <= 5 else 200, "monsterType": kind,
          "assistingParticipantIds": list(assists)}
    if sub:
        ev["monsterSubType"] = sub
    return ev


def make_riot() -> None:
    RIOT.mkdir(exist_ok=True)
    zero = REC.timestamp() - GAME_AT_VIDEO_0 + RIOT_SKEW
    events = [
        kill(190500, ME, 7), special(190500, ME, "KILL_FIRST_BLOOD"),            # antes da gravação
        monster(400200, ME, "HORDE", assists=[2]),                               # nota baixa
        kill(1512000, ME, 8, [2]), kill(1516000, ME, 9), special(1516000, ME, "KILL_MULTI", 2),
        kill(1530000, 8, 1, [7]), kill(1532000, 8, 2), special(1532000, 8, "KILL_MULTI", 2),
        kill(1534000, 8, 4, [10]), special(1534000, 8, "KILL_MULTI", 3),         # triple do Zed inimigo
        kill(1540000, 10, ME),
        monster(1545000, 1, "DRAGON", "EARTH_DRAGON", [ME]),
        monster(1578000, ME, "BARON_NASHOR"), kill(1580000, ME, 6, [4]),         # roubo do Barão
        monster(1600000, ME, "DRAGON", "FIRE_DRAGON"),                           # roubo do dragão
        {"type": "BUILDING_KILL", "timestamp": 1610000, "killerId": ME, "teamId": 200,
         "buildingType": "TOWER_BUILDING", "towerType": "OUTER_TURRET", "assistingParticipantIds": []},
        special(1612000, ME, "KILL_ACE"),
        {"type": "GAME_END", "timestamp": 1625000, "winningTeam": 100},
    ]
    frames = [{"timestamp": m * 60000, "events": [e for e in events if m * 60000 <= e["timestamp"] < (m + 1) * 60000]}
              for m in range(1625000 // 60000 + 1)]
    files = {
        "conta.json": {"puuid": "puuid-jogador-teste", "gameName": "Jogador Teste", "tagLine": "BR1"},
        "ids.json": ["BR1_3000000002", "BR1_3000000001"],
        "BR1_3000000002.json": match("BR1_3000000002", zero, 1625, "KaiSa", 100, steals=2),
        "BR1_3000000002_timeline.json": {
            "metadata": {"matchId": "BR1_3000000002"},
            "info": {"frameInterval": 60000, "frames": frames,
                     "participants": [{"participantId": i, "puuid": f"puuid-{i}"} for i in range(1, 11)]},
        },
        # Partida anterior do mesmo dia: não deve ser escolhida.
        "BR1_3000000001.json": match("BR1_3000000001", zero - 2 * 3600, 1800, "Ahri", 200, steals=0),
    }
    for name, data in files.items():
        (RIOT / name).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    make_video()
    make_riot()
    print(f"Pronto: {VIDEO.name} e {len(list(RIOT.iterdir()))} arquivos em {RIOT}")
