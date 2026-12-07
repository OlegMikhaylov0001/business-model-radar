"""Y Combinator directory via the yc-oss mirror (unofficial; one JSON for all companies)."""

import random
import re
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

import httpx

from bmr.models import Candidate

URL = "https://yc-oss.github.io/api/companies/all.json"
_SEASONS = {"winter": 0, "spring": 1, "summer": 2, "fall": 3}
_BATCH = re.compile(r"(winter|spring|summer|fall)\s+(\d{4})", re.I)


def batch_key(batch: str) -> tuple[int, int] | None:
    m = _BATCH.fullmatch((batch or "").strip())
    return (int(m.group(2)), _SEASONS[m.group(1).lower()]) if m else None


def fetch(client: httpx.Client) -> list[dict[str, Any]]:
    resp = client.get(URL, timeout=60)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list):
        raise ValueError("yc-oss: expected a list")
    return data


def to_candidate(c: dict[str, Any]) -> Candidate:
    launched = c.get("launched_at")
    date = (
        datetime.fromtimestamp(launched, UTC).strftime("%Y-%m-%d")
        if isinstance(launched, int) else None
    )
    text = " ".join(x for x in (c.get("one_liner"), c.get("long_description")) if x)
    return Candidate(
        id=f"yc:{c['slug']}",
        source="yc",
        source_label=f"Y Combinator, {c.get('batch', '?')}",
        source_url=c.get("url") or f"https://www.ycombinator.com/companies/{c['slug']}",
        source_date=date,
        name=c.get("name") or c["slug"],
        website=c.get("website") or None,
        summary=text[:3000],
        category=c.get("subindustry") or c.get("industry"),
        locations=c.get("all_locations") or ", ".join(c.get("regions") or []),
    )


def select(companies: list[dict[str, Any]], *, batches: int, sample: int, skip: set[str],
           seed: str) -> list[Candidate]:
    """Active companies from the latest batches, round-robin across categories for variety."""
    keys = sorted({k for c in companies if (k := batch_key(c.get("batch", "")))}, reverse=True)
    recent = set(keys[:batches])
    pool = [
        c for c in companies
        if batch_key(c.get("batch", "")) in recent and c.get("status") == "Active"
        and c.get("slug") and f"yc:{c['slug']}" not in skip
    ]
    rng = random.Random(seed)
    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in pool:
        by_cat[c.get("subindustry") or c.get("industry") or "?"].append(c)
    for group in by_cat.values():
        rng.shuffle(group)
    cats = sorted(by_cat)
    rng.shuffle(cats)
    picked: list[dict[str, Any]] = []
    while len(picked) < sample and any(by_cat.values()):
        for cat in cats:
            if by_cat[cat] and len(picked) < sample:
                picked.append(by_cat[cat].pop())
    return [to_candidate(c) for c in picked]
