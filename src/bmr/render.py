"""data/radar.json → docs/index.html (one static page, no framework)."""

from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from bmr.config import ROOT, Config
from bmr.models import CRITERIA, Record, Store
from bmr.rank import FACTOR_LABELS

OUT = ROOT / "docs" / "index.html"

REVENUE_FORMATS = {
    "subscription": "подписка",
    "usage": "оплата за использование",
    "transaction_commission": "комиссия с транзакций",
    "marketplace_commission": "комиссия маркетплейса",
    "one_time": "разовая продажа",
    "ads": "реклама",
    "other": "другое",
}
CONFIDENCE = {"high": "высокая", "medium": "средняя", "low": "низкая"}
VERDICT = {"pass": "✓", "fail": "✗", "unclear": "?"}
BASIS = {
    "funding_round": "оценка в раунде",
    "public_market_cap": "капитализация",
    "acquisition": "цена поглощения",
    "press_estimate": "оценка в прессе",
    "none": "нет",
}
STATUS = {
    "passed": "прошла",
    "rejected": "отсеяна",
    "unverified": "не подтверждено",
    "duplicate": "повтор модели",
    "not_a_model": "не бизнес-модель",
    "excluded": "вне области (СНГ)",
    "error": "ошибка обработки",
}


def safe_url(url: str | None) -> str:
    """Only http(s) links reach the page: source data and model output are untrusted."""
    return url if url and url.startswith(("https://", "http://")) else ""


def money(usd: float | None) -> str:
    if usd is None:
        return "—"
    return f"${usd / 1e9:.1f} млрд" if usd >= 1e9 else f"${usd / 1e6:.0f} млн"


def summary(records: list[Record]) -> dict[str, object]:
    status = Counter(r.status for r in records)
    by_criterion = {n: {"rule": 0, "llm": 0} for n in CRITERIA}
    for r in records:
        if r.status == "rejected":
            for n in r.rejected_by:
                by_criterion[n][r.decided_by if r.decided_by == "rule" else "llm"] += 1
    unclear = Counter(n for r in records if r.status == "unverified" for n in r.unclear_on)
    return {"total": len(records), "status": status, "by_criterion": by_criterion,
            "unclear": unclear, "cost": round(sum(r.cost_usd for r in records), 2)}


def render(st: Store, cfg: Config, out: Path = OUT) -> Path:
    env = Environment(loader=FileSystemLoader(ROOT / "src" / "bmr" / "templates"),
                      autoescape=select_autoescape(["html", "j2"]),
                      trim_blocks=True, lstrip_blocks=True)
    env.filters.update(safe_url=safe_url, money=money)
    records = list(st.records.values())
    passed = sorted((r for r in records if r.status == "passed"), key=lambda r: r.rank or 0)
    others = sorted((r for r in records if r.status != "passed"),
                    key=lambda r: (r.status, r.rejected_by, r.candidate.name.lower()))
    last = st.runs[-1] if st.runs else None
    html = env.get_template("index.html.j2").render(
        passed=passed, others=others, s=summary(records), criteria=CRITERIA,
        factors=FACTOR_LABELS, weights=cfg.weights, formats=REVENUE_FORMATS,
        conf=CONFIDENCE, verdict=VERDICT, basis=BASIS, status_label=STATUS,
        last_run=last, runs=len(st.runs), min_usd=cfg.min_valuation_usd,
        generated=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out
