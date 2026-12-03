"""API da Riot (Account-V1 e Match-V5) com cache local: partida terminada não muda mais,
então depois de baixada ela não depende da chave (que vence a cada 24 h)."""

import json
import re
import time
from pathlib import Path
from urllib.parse import quote

import requests

KEY_URL = "https://developer.riotgames.com"


class RiotError(RuntimeError):
    pass


class Riot:
    def __init__(self, cfg: dict, cache_dir: Path):
        self.key = cfg["riot"]["api_key"]
        self.base = f"https://{cfg['riot']['routing']}.api.riotgames.com"
        self.cache = cache_dir
        self.cache.mkdir(parents=True, exist_ok=True)
        self.http = requests.Session()
        # Testes: respostas da API lidas de uma pasta (teste/riot), sem chave nem internet.
        self.fake = Path(cfg["riot"]["simulada"]) if cfg["riot"].get("simulada") else None

    def _get(self, path: str, params: dict | None = None):
        if self.fake:
            return self._fake_get(path)
        if not self.key:
            raise RiotError(f"Falta a chave da API da Riot. Gere uma em {KEY_URL} e coloque no "
                            "config.toml ([riot] api_key) ou na variável RIOT_API_KEY.")
        if not self.key.startswith("RGAPI-"):
            raise RiotError(f"O que está em api_key não é uma chave da Riot (elas começam com RGAPI-). "
                            f"Copie a Development API Key em {KEY_URL}.")
        for _ in range(5):
            try:
                resp = self.http.get(self.base + path, params=params, timeout=20,
                                     headers={"X-Riot-Token": self.key})
            except requests.RequestException as e:
                raise RiotError(f"Sem conexão com a API da Riot ({e})") from e
            if resp.status_code == 429:  # chave de desenvolvimento: 100 requisições a cada 2 min
                time.sleep(int(resp.headers.get("Retry-After", 10)))
                continue
            if resp.status_code in (401, 403):
                raise RiotError(f"A Riot recusou a chave da API (vencida?). Gere outra em {KEY_URL}.")
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.json()
        raise RiotError("A API da Riot continua limitando as requisições; tente de novo daqui a pouco.")

    def _fake_get(self, path: str):
        if "/accounts/by-riot-id/" in path:
            name = "conta.json"
        elif path.endswith("/ids"):
            name = "ids.json"
        elif path.endswith("/timeline"):
            name = f"{path.split('/')[-2]}_timeline.json"
        else:
            name = f"{path.split('/')[-1]}.json"
        file = self.fake / name
        return json.loads(file.read_text(encoding="utf-8")) if file.exists() else None

    def _cached(self, name: str, path: str):
        file = self.cache / name
        if file.exists():
            return json.loads(file.read_text(encoding="utf-8"))
        data = self._get(path)
        if data is not None:
            file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data

    def puuid(self, riot_id: str) -> str:
        name, sep, tag = riot_id.partition("#")
        if not sep:
            raise RiotError(f'Riot ID "{riot_id}" sem a TAG (use o formato "Nome#TAG").')
        slug = re.sub(r"[^\w-]+", "_", riot_id.lower())
        data = self._cached(f"conta_{slug}.json",
                            f"/riot/account/v1/accounts/by-riot-id/{quote(name)}/{quote(tag)}")
        if not data:
            raise RiotError(f"Conta {riot_id} não encontrada na Riot.")
        return data["puuid"]

    def match_ids(self, puuid: str, start: float | None = None, end: float | None = None,
                  count: int = 20) -> list[str]:
        params = {"count": count}
        if start:
            params["startTime"] = int(start)
        if end:
            params["endTime"] = int(end)
        return self._get(f"/lol/match/v5/matches/by-puuid/{puuid}/ids", params) or []

    def match(self, match_id: str) -> dict:
        data = self._cached(f"{match_id}.json", f"/lol/match/v5/matches/{match_id}")
        if not data:
            raise RiotError(f"Partida {match_id} não encontrada.")
        return data

    def timeline(self, match_id: str) -> dict:
        data = self._cached(f"{match_id}_timeline.json", f"/lol/match/v5/matches/{match_id}/timeline")
        if not data:
            raise RiotError(f"Linha do tempo da partida {match_id} não encontrada.")
        return data


def game_window(match: dict) -> tuple[float, float]:
    """Epoch (s) em que o relógio do jogo marcou 0:00 e em que a partida acabou."""
    info = match["info"]
    start = info["gameStartTimestamp"] / 1000
    return start, start + info["gameDuration"]


def participant(match: dict, puuid: str) -> dict | None:
    return next((p for p in match["info"]["participants"] if p["puuid"] == puuid), None)
