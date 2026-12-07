"""Readiness index for a 3-month test: weighted factors, deterministic, explainable."""

from rapidfuzz import fuzz

from bmr.models import Factors, Record

FACTOR_LABELS = {
    "time_to_mvp": "время до MVP",
    "channel": "канал к первым клиентам",
    "sales_cycle": "цикл сделки",
    "payment_friction": "трение первой оплаты",
    "regulatory": "регуляторика и доверие",
}


def index(f: Factors, weights: dict[str, float]) -> float:
    total = sum(weights.values())
    score = sum(w * (getattr(f, k).score - 1) / 4 for k, w in weights.items())
    return round(100 * score / total, 1)


def explain(f: Factors) -> str:
    items = sorted(FACTOR_LABELS, key=lambda k: getattr(f, k).score, reverse=True)
    best, worst = items[0], items[-1]
    b, w = getattr(f, best), getattr(f, worst)
    return (f"Сильнее всего: {FACTOR_LABELS[best]} ({b.score}/5) — {b.why} "
            f"Слабее всего: {FACTOR_LABELS[worst]} ({w.score}/5) — {w.why}")


def assign(records: list[Record], weights: dict[str, float]) -> None:
    """Index and place for every passed record; place 1 = most promising."""
    passed = [r for r in records if r.status == "passed" and r.screen]
    for r in passed:
        assert r.screen
        r.index = index(r.screen.factors, weights)
        r.rank_why = explain(r.screen.factors)
    passed.sort(key=lambda r: (-(r.index or 0), r.candidate.name.lower()))
    for place, r in enumerate(passed, 1):
        r.rank = place
    for r in records:
        if r.status != "passed":
            r.rank = None


def _similar(a: str, b: str) -> float:
    # token_sort, not token_set: "ai-agent" must not swallow "ai-agent-healthcare-billing".
    return fuzz.token_sort_ratio(a.replace("-", " "), b.replace("-", " "))


def find_duplicate(key: str, known: dict[str, str], threshold: int) -> str | None:
    """Record id whose archetype_key matches `key`; `known` maps key → record id."""
    norm = key.strip().lower()
    if norm in known:
        return known[norm]
    best = max(known, key=lambda k: _similar(norm, k), default=None)
    if best is not None and _similar(norm, best) >= threshold:
        return known[best]
    return None
