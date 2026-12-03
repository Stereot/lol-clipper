import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_PATH = ROOT / "config.example.toml"
CONFIG_PATH = ROOT / "config.toml"


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: str | Path | None = None) -> dict:
    """Carrega config.example.toml como padrão e sobrepõe com config.toml."""
    with open(EXAMPLE_PATH, "rb") as f:
        cfg = tomllib.load(f)

    user_path = Path(path) if path else CONFIG_PATH
    if user_path.exists():
        with open(user_path, "rb") as f:
            try:
                cfg = _merge(cfg, tomllib.load(f))
            except tomllib.TOMLDecodeError as e:
                raise SystemExit(f"[x] Erro no {user_path.name}: {e}\n    Confira aspas e colchetes. "
                                 "Caminhos com \\ precisam de aspas simples: 'S:\\pasta'.") from e

    key = os.environ.get("RIOT_API_KEY")
    if key:
        cfg["riot"]["api_key"] = key
    return cfg


def output_dir(cfg: dict) -> Path:
    configured = cfg["paths"].get("output_dir")
    path = Path(configured) if configured else Path.home() / "Videos" / "lol-clipper"
    path.mkdir(parents=True, exist_ok=True)
    return path


def recordings_dir(cfg: dict) -> Path:
    configured = cfg["paths"].get("recordings_dir")
    path = Path(configured) if configured else output_dir(cfg) / "gravacoes"
    path.mkdir(parents=True, exist_ok=True)
    return path
