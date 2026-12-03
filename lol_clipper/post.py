"""Post de cada corte: 3 títulos, legenda para TikTok/Instagram/Shorts, hashtags e o porquê.

Quem escreve, nesta ordem ([ia] provedor = "auto"):
1. API da Anthropic, se houver chave ([ia] api_key ou ANTHROPIC_API_KEY);
2. Claude Code (usa o plano do Claude): o `claude` do PATH ou o que vem no app de desktop;
3. um texto pronto montado com os dados da partida (sem IA).
"""

import json
import os
import re
import subprocess
from pathlib import Path

from .config import output_dir

MODEL = "claude-opus-5-5"

SCHEMA = {
    "type": "object",
    "properties": {
        "titulos": {"type": "array", "items": {"type": "string"}},
        "legenda": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "porque": {"type": "string"},
    },
    "required": ["titulos", "legenda", "hashtags", "porque"],
    "additionalProperties": False,
}

SYSTEM = """Você escreve posts de cortes verticais de League of Legends para TikTok, Reels e Shorts,
em português do Brasil, com a linguagem de quem joga LoL (pode usar gírias do jogo como "outplay",
"roubou o barão", "jogou muito"). Nada de travessão, nada de clichês de IA ("descubra", "incrível jornada"),
nada de inventar fatos que não estão nos dados do corte."""

INSTRUCTIONS = """Entregue um JSON com:
- "titulos": 3 títulos curtos para a tela do vídeo (até 7 palavras, sem ponto final, em MAIÚSCULAS, cada um com um ângulo diferente: o lance em si, uma provocação/pergunta, um exagero divertido).
- "legenda": legenda do post. Primeira linha é o gancho (até 90 caracteres). Depois 1 a 3 linhas curtas separadas por \\n com o contexto do lance. Última linha é uma pergunta para o público comentar. Sem hashtags dentro da legenda.
- "hashtags": 6 a 9 hashtags em minúsculas, sem o #, misturando gerais (leagueoflegends, lol, lolbrasil) com o campeão e o lance.
- "porque": uma frase dizendo por que esse corte prende."""

QUEUES = {420: "ranqueada solo/duo", 440: "ranqueada flex", 450: "ARAM", 400: "normal", 430: "normal",
          490: "normal", 1700: "Arena", 1900: "URF", 900: "URF"}


class PostError(RuntimeError):
    pass


# --- contexto ----------------------------------------------------------------------------

def _mmss(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def context(cfg: dict, meta: dict, entry: dict) -> dict:
    """Tudo o que se sabe do corte: campeão, partida, lances e a fala."""
    head = max(reversed(entry["moments"]), key=lambda m: m["score"]) if entry["moments"] else None
    ctx = {
        "campeao": meta.get("campeao"),
        "resultado": {"Vitoria": "vitória", "Derrota": "derrota"}.get(meta.get("resultado") or ""),
        "titulo": entry.get("titulo") or entry["label"],
        "lance": head["label"] if head else entry["label"],
        "minuto": _mmss(head["time"]) if head else None,
        "lances": [f'{_mmss(m["time"])} {m["label"]}' for m in entry["moments"]],
        "fala": " ".join(b[2] for b in entry.get("legenda") or []),
        "duracao": round(entry["video_time"][1] - entry["video_time"][0]),
        "fila": None, "kda": None, "vitimas": [],
    }
    match_id = meta.get("partida")
    cache = output_dir(cfg) / "riot"
    match_file = cache / f"{match_id}.json"
    if match_id and match_file.exists():
        match = json.loads(match_file.read_text(encoding="utf-8"))
        info = match["info"]
        ctx["fila"] = QUEUES.get(info.get("queueId"), info.get("gameMode", "").lower() or None)
        me = next((p for p in info["participants"] if p.get("championName") == ctx["campeao"]), None)
        if me:
            ctx["kda"] = f'{me.get("kills", 0)}/{me.get("deaths", 0)}/{me.get("assists", 0)}'
            ctx["vitimas"] = _victims(cache / f"{match_id}_timeline.json", info, me, entry)
    return ctx


def _victims(timeline_file: Path, info: dict, me: dict, entry: dict) -> list[str]:
    """Campeões que o jogador abateu dentro do corte."""
    if not timeline_file.exists():
        return []
    champs = {p["participantId"]: p.get("championName", "?") for p in info["participants"]}
    start, end = entry["game_time"]
    timeline = json.loads(timeline_file.read_text(encoding="utf-8"))
    return [champs.get(ev.get("victimId"), "?")
            for frame in timeline["info"]["frames"] for ev in frame.get("events", [])
            if ev["type"] == "CHAMPION_KILL" and ev.get("killerId") == me["participantId"]
            and start <= ev["timestamp"] / 1000 <= end]


def _prompt(ctx: dict) -> str:
    lines = [f"Campeão: {ctx['campeao'] or 'desconhecido (corte com todos os jogadores)'}"]
    if ctx["fila"]:
        lines.append(f"Fila: {ctx['fila']}")
    if ctx["resultado"]:
        lines.append(f"Resultado da partida: {ctx['resultado']}")
    if ctx["kda"]:
        lines.append(f"KDA final do jogador: {ctx['kda']}")
    lines.append(f"Lance principal: {ctx['lance']}" + (f" aos {ctx['minuto']} de jogo" if ctx["minuto"] else ""))
    if ctx["lances"]:
        lines.append("Lances dentro do corte: " + "; ".join(ctx["lances"]))
    if ctx["vitimas"]:
        lines.append("Campeões abatidos no corte: " + ", ".join(ctx["vitimas"]))
    lines.append(f"Duração do corte: {ctx['duracao']} s")
    if ctx["fala"]:
        lines.append(f'O que o jogador falou no corte: "{ctx["fala"]}"')
    return "DADOS DO CORTE:\n" + "\n".join(lines) + "\n\n" + INSTRUCTIONS


# --- provedores --------------------------------------------------------------------------

def claude_code_path() -> Path | None:
    """O `claude` do PATH ou, se não houver, o mais novo que vem no app de desktop do Claude."""
    from shutil import which
    if found := which("claude"):
        return Path(found)
    root = Path(os.environ.get("APPDATA", "")) / "Claude" / "claude-code"
    exes = list(root.glob("*/*/claude.exe")) if root.is_dir() else []

    def version(p: Path):
        return tuple(int(x) for x in re.findall(r"\d+", p.parent.parent.name)[:3])
    return max(exes, key=version, default=None)


def _api_key(cfg: dict) -> str:
    return (cfg.get("ia") or {}).get("api_key") or os.environ.get("ANTHROPIC_API_KEY", "")


def _via_api(key: str, prompt: str) -> dict:
    try:
        import anthropic
    except ImportError as e:
        raise PostError("falta o pacote anthropic (pip install anthropic)") from e
    client = anthropic.Anthropic(api_key=key)
    try:
        # fallbacks="default": se o modelo recusar, a própria API repete num modelo alternativo.
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.AuthenticationError as e:
        raise PostError("a chave da Anthropic foi recusada") from e
    except anthropic.RateLimitError as e:
        raise PostError("limite de uso da API da Anthropic; tente de novo daqui a pouco") from e
    except anthropic.APIConnectionError as e:
        raise PostError("sem conexão com a API da Anthropic") from e
    except anthropic.APIStatusError as e:
        raise PostError(f"a API da Anthropic respondeu {e.status_code}") from e
    if response.stop_reason == "refusal":
        raise PostError("o modelo recusou escrever este post")
    text = next((b.text for b in response.content if b.type == "text"), "")
    return json.loads(text)


def _via_claude_code(exe: Path, prompt: str) -> dict:
    full = (f"{SYSTEM}\n\n{prompt}\n\nResponda SOMENTE com o objeto JSON, sem texto antes ou depois "
            "e sem bloco de código.")
    # Sem as variáveis de uma sessão do app do Claude (o painel pode ter sido aberto por ela): com
    # elas o Claude Code espera o login do app em vez de usar o login feito nele.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("CLAUDE")}
    try:
        run = subprocess.run([str(exe), "-p", full, "--output-format", "json"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=180, env=env)
    except subprocess.TimeoutExpired as e:
        raise PostError("o Claude Code demorou demais para responder") from e
    try:
        out = json.loads(run.stdout)
    except json.JSONDecodeError as e:
        raise PostError(f"resposta estranha do Claude Code: {run.stderr.strip()[:200] or run.stdout[:200]}") from e
    result = str(out.get("result", ""))
    if out.get("is_error"):
        if "login" in result.lower():
            raise PostError(f"o Claude Code não está logado. Abra o PowerShell, rode  & \"{exe}\"  e digite /login")
        raise PostError(f"o Claude Code respondeu com erro: {result[:200]}")
    match = re.search(r"\{.*\}", result, re.S)  # tolera texto ou ``` em volta
    if not match:
        raise PostError("o Claude Code não devolveu JSON")
    return json.loads(match.group(0))


def _template(ctx: dict) -> dict:
    champ = (ctx["campeao"] or "").upper()
    lance = ctx["lance"].split(" · ")[0]
    titulos = [f"{lance} DE {champ}" if champ else lance,
               f"{lance} AOS {ctx['minuto'].split(':')[0]} MINUTOS" if ctx["minuto"] else f"{lance} ABSURDO",
               "VOCÊ TERIA FEITO ISSO?"]
    corpo = f"{lance.capitalize()}{' de ' + ctx['campeao'] if ctx['campeao'] else ''}"
    if ctx["minuto"]:
        corpo += f" aos {ctx['minuto']} de jogo"
    if ctx["resultado"]:
        corpo += f" ({ctx['resultado']})"
    tags = ["leagueoflegends", "lol", "lolbrasil", "gameplay", "clips"]
    if ctx["campeao"]:
        tags.insert(3, re.sub(r"[^a-z0-9]", "", ctx["campeao"].lower()))
    tags.append(re.sub(r"[^a-z0-9]", "", lance.lower().replace("ã", "a")))
    return {"titulos": titulos, "legenda": f"{corpo}.\nQual nota você dá pra esse lance?",
            "hashtags": tags, "porque": "Texto pronto, sem IA."}


def _clean(post: dict) -> dict:
    return {
        "titulos": [str(t).strip().rstrip(".").upper() for t in post.get("titulos", [])][:3],
        "legenda": str(post.get("legenda", "")).strip(),
        "hashtags": [re.sub(r"^#", "", str(h).strip().lower()) for h in post.get("hashtags", []) if str(h).strip()],
        "porque": str(post.get("porque", "")).strip(),
    }


def provider(cfg: dict) -> tuple[str, str]:
    """(provedor que será usado, descrição para a interface)."""
    choice = (cfg.get("ia") or {}).get("provedor", "auto")
    if choice in ("auto", "api") and _api_key(cfg):
        return "api", f"API da Anthropic ({MODEL})"
    if choice in ("auto", "claude-code") and (exe := claude_code_path()):
        return "claude-code", f"Claude Code do seu plano ({exe.parent.parent.name})"
    return "modelo", "texto pronto, sem IA"


def write(cfg: dict, meta: dict, entry: dict) -> dict:
    """Gera o post. Se a IA falhar, avisa e entrega o texto pronto (o corte nunca fica sem post)."""
    ctx = context(cfg, meta, entry)
    kind, label = provider(cfg)
    try:
        if kind == "api":
            raw = _via_api(_api_key(cfg), _prompt(ctx))
        elif kind == "claude-code":
            raw = _via_claude_code(claude_code_path(), _prompt(ctx))
        else:
            raw = _template(ctx)
        post = {**_clean(raw), "feito_por": label}
    except (PostError, json.JSONDecodeError) as e:
        print(f"  ! Post com IA falhou ({e}). Usando o texto pronto.")
        post = {**_clean(_template(ctx)), "feito_por": "texto pronto, sem IA", "aviso": str(e)}
    return post
