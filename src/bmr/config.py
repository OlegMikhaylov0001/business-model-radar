from pathlib import Path

import yaml
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[2]


class YCConfig(BaseModel):
    batches: int = 4
    sample: int = 30


class FeedConfig(BaseModel):
    key: str     # id prefix: "<key>:<hash of the link>"; must not change once records exist
    label: str   # shown on the card as "Где найдено"
    url: str
    sample: int = 4


class Sources(BaseModel):
    yc: YCConfig = YCConfig()
    feeds: list[FeedConfig] = []


class Config(BaseModel):
    model: str = "sonnet"
    timeout_s: float = 300
    call_budget_usd: float = 0.30
    workers: int = 4
    min_valuation_usd: float = 300_000_000
    sources: Sources = Sources()
    weights: dict[str, float]
    dedup_threshold: int = 88


def load(path: Path = ROOT / "config" / "radar.yaml") -> Config:
    return Config.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
