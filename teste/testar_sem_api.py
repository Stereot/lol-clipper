"""Roda o lol_clipper com a API da Riot simulada pelos arquivos de teste/riot.

    .venv\\Scripts\\python teste\\testar_sem_api.py cortar --refazer
    .venv\\Scripts\\python teste\\testar_sem_api.py cortar --refazer --todos

A pasta de gravações vira teste/ e a saída vai para teste/saida/.
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from lol_clipper import __main__ as cli  # noqa: E402
from lol_clipper import config, riot  # noqa: E402


def fake_get(self, path, params=None):
    if "/accounts/by-riot-id/" in path:
        name = "conta.json"
    elif path.endswith("/ids"):
        name = "ids.json"
    elif path.endswith("/timeline"):
        name = f"{path.split('/')[-2]}_timeline.json"
    else:
        name = f"{path.split('/')[-1]}.json"
    print(f"    [API simulada] GET {path}")
    file = HERE / "riot" / name
    return json.loads(file.read_text(encoding="utf-8")) if file.exists() else None


def test_config(path=None):
    cfg = config.load_config(path)
    cfg["riot"]["api_key"] = "teste"
    cfg["riot"]["contas"] = ["Jogador Teste#BR1"]
    cfg["paths"]["output_dir"] = str(HERE / "saida")
    cfg["paths"]["recordings_dir"] = str(HERE)
    return cfg


riot.Riot._get = fake_get
cli.load_config = test_config
cli.main()
