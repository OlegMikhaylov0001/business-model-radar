import json
from pathlib import Path

from bmr.config import ROOT
from bmr.models import Store

PATH = ROOT / "data" / "radar.json"


def load(path: Path = PATH) -> Store:
    if not path.exists():
        return Store()
    return Store.model_validate_json(path.read_text(encoding="utf-8"))


def save(store: Store, path: Path = PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = store.model_dump(mode="json")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                   encoding="utf-8")
    tmp.replace(path)
