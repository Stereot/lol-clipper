"""Transforma a linha do tempo da partida (API da Riot, Match-V5) em cortes com nota."""

from dataclasses import dataclass, field

MULTIKILL = {
    2: ("double_kill", "DOUBLE KILL"),
    3: ("triple_kill", "TRIPLE KILL"),
    4: ("quadra_kill", "QUADRA KILL"),
    5: ("penta_kill", "PENTAKILL"),
}

# monsterType -> (chave normal, chave de roubo, rótulo, rótulo de roubo)
OBJECTIVES = {
    "DRAGON": ("dragon", "dragon_steal", "DRAGÃO", "ROUBOU O DRAGÃO"),
    "ELDER_DRAGON": ("elder", "elder_steal", "DRAGÃO ANCIÃO", "ROUBOU O ANCIÃO"),
    "BARON_NASHOR": ("baron", "baron_steal", "BARÃO", "ROUBOU O BARÃO"),
    "RIFTHERALD": ("herald", "herald_steal", "ARAUTO", "ROUBOU O ARAUTO"),
    "HORDE": ("voidgrub", "voidgrub", "VASTILARVAS", "VASTILARVAS"),
    "ATAKHAN": ("atakhan", "atakhan_steal", "ATAKHAN", "ROUBOU O ATAKHAN"),
}
# Ordem de preferência ao decidir qual abate de objetivo foi o roubo.
_STEAL_WEIGHT = {"BARON_NASHOR": 5, "ELDER_DRAGON": 4, "ATAKHAN": 3, "DRAGON": 2, "RIFTHERALD": 1}


# Categorias dos lances (filtros e cores no Estúdio).
CATEGORIES = ("abate", "assistencia", "luta", "objetivo", "estrutura", "morte")


@dataclass
class Moment:
    time: float  # tempo de jogo (s)
    score: float
    key: str
    label: str
    cat: str = "abate"


@dataclass
class Clip:
    start: float  # tempo de jogo (s)
    end: float
    moments: list[Moment] = field(default_factory=list)

    @property
    def score(self) -> float:
        return sum(m.score for m in self.moments)

    @property
    def headline(self) -> Moment:
        # Empate fica com o mais recente: o multikill chega logo depois do abate
        # que o completou (um 2º abate solo vale 25, igual ao DOUBLE KILL).
        return max(reversed(self.moments), key=lambda m: m.score)


def _monster(ev: dict) -> str:
    if ev.get("monsterSubType") == "ELDER_DRAGON":
        return "ELDER_DRAGON"
    return ev.get("monsterType", "")


def _likely_steals(events: list[dict], participants: list[dict]) -> set[int]:
    """Índices dos abates de objetivo que provavelmente foram roubos.

    A Riot só informa quantos objetivos cada jogador roubou (challenges.epicMonsterSteals).
    Quem rouba quase sempre mata sozinho, então ficam os abates dele com menos assistências.
    """
    stolen = set()
    for p in participants:
        count = int((p.get("challenges") or {}).get("epicMonsterSteals", 0))
        if not count:
            continue
        kills = [i for i, ev in enumerate(events)
                 if ev["type"] == "ELITE_MONSTER_KILL" and ev.get("killerId") == p["participantId"]
                 and _monster(ev) in _STEAL_WEIGHT]
        kills.sort(key=lambda i: (len(events[i].get("assistingParticipantIds") or []),
                                  -_STEAL_WEIGHT[_monster(events[i])]))
        stolen.update(kills[:count])
    return stolen


def timeline_moments(match: dict, timeline: dict, focus: int | None, scores: dict,
                     wide: bool = False) -> list[Moment]:
    """Lances da partida. focus = participantId do jogador em foco; None = todos os jogadores.

    wide = lista ampla para o Estúdio: inclui também as mortes, os abates do time e os
    objetivos do time perto das lutas do jogador, os aliados que caíram nessas lutas e as
    lutas em que ele sobreviveu. Quem escolhe o que vira corte é o usuário."""
    participants = match["info"]["participants"]
    champion = {p["participantId"]: p.get("championName", "?").upper() for p in participants}
    events = [ev for frame in timeline["info"]["frames"] for ev in frame.get("events", [])]
    steals = _likely_steals(events, participants)
    moments = []

    def add(ev: dict, key: str, label: str, who: int, cat: str, bonus: float = 0, factor: float = 1,
            keep_zero: bool = False):
        score = (scores.get(key, 0) + bonus) * factor
        if score > 0 or keep_zero:
            if focus is None:
                label = f"{label} · {champion.get(who, '?')}"
            moments.append(Moment(ev["timestamp"] / 1000, score, key, label, cat))

    def counts(pid: int | None) -> bool:
        return bool(pid) and (focus is None or pid == focus)

    # Lutas em que o jogador em foco participou (abate ou assistência). Os abates do time
    # nessas lutas também contam: sem isso, partida de suporte quase nunca gera corte.
    team = {p["participantId"]: p.get("teamId") for p in participants}
    # Suporte (posição UTILITY na Riot): a assistência é o lance dele, então vale mais.
    support = focus is not None and any(
        p["participantId"] == focus and p.get("teamPosition") == "UTILITY" for p in participants)
    fought = [ev["timestamp"] / 1000 for ev in events if ev["type"] == "CHAMPION_KILL" and focus is not None
              and (ev.get("killerId") == focus or focus in (ev.get("assistingParticipantIds") or []))]
    near = 20 if wide else 10  # segundos de distância de uma luta do jogador

    def in_fight(ev: dict) -> bool:
        return any(abs(ev["timestamp"] / 1000 - t) <= near for t in fought)

    def ally(pid: int | None) -> bool:
        return focus is not None and bool(pid) and pid != focus and team.get(pid) == team.get(focus)

    for i, ev in enumerate(events):
        kind = ev["type"]
        killer = ev.get("killerId", 0)
        assisters = ev.get("assistingParticipantIds") or []
        if kind == "CHAMPION_KILL":
            victim = ev.get("victimId")
            if counts(killer):
                solo = 0 if assisters else scores.get("solo_kill_bonus", 0)
                add(ev, "kill", "ABATE" if assisters else "SOLO KILL", killer, "abate", solo)
            elif focus in assisters:
                add(ev, "assist_support" if support else "assist", "ASSISTÊNCIA", focus, "assistencia")
            elif ally(killer) and in_fight(ev):
                add(ev, "team_kill", "TEAMFIGHT", focus, "luta")
            elif wide and ally(victim) and in_fight(ev):
                add(ev, "team_kill", "ALIADO CAIU", focus, "luta", factor=0.34)
            if focus is not None and victim == focus:
                add(ev, "death", "MORREU", focus, "morte", keep_zero=wide)
        elif kind == "CHAMPION_SPECIAL_KILL" and counts(killer):
            kill_type = ev.get("killType")
            if kill_type == "KILL_MULTI":
                streak = min(int(ev.get("multiKillLength", 2)), 5)
                if streak in MULTIKILL:
                    add(ev, *MULTIKILL[streak], killer, "abate")
            elif kill_type == "KILL_FIRST_BLOOD":
                add(ev, "first_blood", "FIRST BLOOD", killer, "abate")
            elif kill_type == "KILL_ACE":
                add(ev, "ace", "ACE", killer, "abate")
        elif kind == "ELITE_MONSTER_KILL" and _monster(ev) in OBJECTIVES:
            key, steal_key, label, steal_label = OBJECTIVES[_monster(ev)]
            if counts(killer):
                if i in steals:
                    add(ev, steal_key, steal_label, killer, "objetivo")
                else:
                    add(ev, key, label, killer, "objetivo")
            elif wide and (ally(killer) or focus in assisters):
                add(ev, key, f"{label} DO TIME", focus, "objetivo", factor=0.5)
        elif kind == "BUILDING_KILL" and counts(killer):
            if ev.get("buildingType") == "TOWER_BUILDING":
                add(ev, "turret", "TORRE", killer, "estrutura")
            elif ev.get("buildingType") == "INHIBITOR_BUILDING":
                add(ev, "inhibitor", "INIBIDOR", killer, "estrutura")

    if wide and focus is not None:
        moments += _survived(events, focus, ally, fought)
    return sorted(moments, key=lambda m: m.time)


def _survived(events: list[dict], focus: int, ally, fought: list[float]) -> list[Moment]:
    """Lutas do jogador em que aliados caíram e ele não: "saiu vivo" (nenhum evento da Riot
    registra isso diretamente). Um marcador por luta, no último abate dela."""
    kills = sorted((ev for ev in events if ev["type"] == "CHAMPION_KILL"), key=lambda ev: ev["timestamp"])
    out, cluster = [], []

    def close():
        times = [ev["timestamp"] / 1000 for ev in cluster]
        took_part = any(min(times) - 10 <= t <= max(times) + 10 for t in fought)
        lost_ally = any(ally(ev.get("victimId")) for ev in cluster)
        died = any(ev.get("victimId") == focus for ev in cluster)
        if took_part and lost_ally and not died:
            out.append(Moment(max(times), 8, "survived", "SOBREVIVEU", "luta"))

    for ev in kills:
        if cluster and ev["timestamp"] - cluster[-1]["timestamp"] > 15000:
            close()
            cluster = []
        cluster.append(ev)
    if cluster:
        close()
    return out


def find_clips(moments: list[Moment], cfg: dict) -> list[Clip]:
    """Agrupa momentos próximos em cortes e devolve os melhores em ordem cronológica."""
    c = cfg["clips"]
    groups: list[list[Moment]] = []
    for m in moments:
        if groups and m.time - groups[-1][-1].time <= c["merge_gap"]:
            groups[-1].append(m)
        else:
            groups.append([m])

    clips = []
    for group in groups:
        start = max(0.0, group[0].time - c["pre_seconds"])
        end = group[-1].time + c["post_seconds"]
        # Corte longo demais: mantém o final, que é onde está o clímax.
        if end - start > c["max_duration"]:
            start = end - c["max_duration"]
        clips.append(Clip(start, end, group))

    clips = [cl for cl in clips if cl.score >= c["min_score"]]
    clips.sort(key=lambda cl: cl.score, reverse=True)
    clips = clips[: c["max_clips"]]
    return sorted(clips, key=lambda cl: cl.start)
