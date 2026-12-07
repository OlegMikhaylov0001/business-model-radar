"""Turn model answers into verdicts. Code, not the model, has the last word on criterion 5."""

from bmr.models import Confidence, CriterionCheck, Evidence, LinkCheck, Screen

_ORDER: dict[Confidence, int] = {"low": 0, "medium": 1, "high": 2}


def cap(conf: Confidence, ceiling: Confidence) -> Confidence:
    return conf if _ORDER[conf] <= _ORDER[ceiling] else ceiling


def screen_outcome(s: Screen) -> tuple[list[int], list[int]]:
    """(failed criteria, unclear criteria) among 1–4."""
    checks = {1: s.c1, 2: s.c2, 3: s.c3, 4: s.c4}
    failed = [n for n, c in checks.items() if c.verdict == "fail"]
    unclear = [n for n, c in checks.items() if c.verdict == "unclear"]
    return failed, unclear


def criterion5(ev: Evidence, link: LinkCheck, min_usd: float) -> CriterionCheck:
    """Final criterion-5 check from the model's evidence and our own look at the link."""
    if ev.verdict == "fail":
        return CriterionCheck(verdict="fail", confidence=ev.confidence, reason=ev.reason)
    if ev.valuation_usd is not None and ev.valuation_usd < min_usd and ev.verdict == "pass":
        return CriterionCheck(
            verdict="fail", confidence="medium",
            reason=f"Найденная оценка ${ev.valuation_usd / 1e6:.0f}M ниже порога. {ev.reason}",
        )
    if ev.verdict == "unclear" or ev.valuation_usd is None:
        return CriterionCheck(verdict="unclear", confidence="low", reason=ev.reason)
    # The model says pass. Without a working source it is a claim, not evidence.
    if not ev.source_url:
        return CriterionCheck(verdict="unclear", confidence="low",
                              reason=f"Нет ссылки на источник. {ev.reason}")
    if not link.reachable and not link.blocked:
        return CriterionCheck(verdict="unclear", confidence="low",
                              reason=f"Источник не открылся: {link.note}. {ev.reason}")
    if link.reachable and link.mentions_company is False:
        # The page opened and does not name the analog: it does not support the claim.
        return CriterionCheck(verdict="unclear", confidence="low",
                              reason=f"Источник не подтверждает: {link.note}. {ev.reason}")
    conf = ev.confidence
    if link.blocked:
        conf = cap(conf, "medium")
    if not (link.page_date or ev.source_date):
        conf = cap(conf, "low")
    return CriterionCheck(verdict="pass", confidence=conf, reason=ev.reason)
