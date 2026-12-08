"""sources → prefilter → pass 1 (criteria 1–4) → dedup → pass 2 (criterion 5) → rank → store."""

from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import zip_longest

import httpx

from bmr import decide, linkcheck, llm, prefilter, rank, store
from bmr.config import ROOT, Config
from bmr.models import Candidate, Evidence, Record, RunInfo, Screen, Store
from bmr.sources import feeds, yc

Log = Callable[[str], None]
Asker = Callable[..., llm.LLMResult]

SCREEN_PROMPT = (ROOT / "prompts" / "screen.md").read_text(encoding="utf-8")
VERIFY_PROMPT = (ROOT / "prompts" / "verify.md").read_text(encoding="utf-8")


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def needs_retry(r: Record) -> bool:
    """Processing errors and models whose criterion 5 was never checked get another go."""
    return r.status == "error" or awaits_c5(r)


def budget_hit(r: Record) -> bool:
    return "budget" in (r.error or "").lower()


def awaits_c5(r: Record) -> bool:
    """Passed criteria 1–4, criterion 5 never checked (stopped by the cost limit or killed)."""
    if r.screen is None or r.evidence is not None or r.status != "unverified":
        return False
    if budget_hit(r):  # a retry would hit the same per-call ceiling again
        return False
    return r.unclear_on == [5] and decide.screen_outcome(r.screen) == ([], [])


def collect(cfg: Config, st: Store, http: httpx.Client, seed: str, log: Log) -> list[Candidate]:
    retry = [r.candidate for r in st.records.values() if needs_retry(r)]
    if retry:
        log(f"Повторная попытка для {len(retry)} незавершённых")
    skip = set(st.records)
    lists: list[list[Candidate]] = []
    try:
        lists.append(yc.select(yc.fetch(http), batches=cfg.sources.yc.batches,
                               sample=cfg.sources.yc.sample, skip=skip, seed=seed))
    except (httpx.HTTPError, ValueError) as exc:
        log(f"YC: источник недоступен ({type(exc).__name__})")
    for f in cfg.sources.feeds:
        try:
            lists.append(feeds.parse(feeds.fetch(http, f.url), key=f.key, label=f.label,
                                     sample=f.sample, skip=skip))
        except Exception as exc:  # noqa: BLE001 — a broken feed must not stop the run
            log(f"{f.label}: источник недоступен ({type(exc).__name__})")
    # Interleave sources so that --limit takes from each of them.
    return retry + [c for group in zip_longest(*lists) for c in group if c is not None]


def screen_message(c: Candidate) -> str:
    return (f"<candidate>\nИсточник: {c.source_label}\nНазвание: {c.name}\n"
            f"Категория: {c.category or '—'}\nЛокации: {c.locations or '—'}\n"
            f"Сайт: {c.website or '—'}\nОписание: {c.summary}\n</candidate>")


def verify_message(c: Candidate, s: Screen) -> str:
    return (f"Модель: {s.model_name}\nНа чём зарабатывает: {s.revenue}\n"
            f"Формат выручки: {s.revenue_format}\nКлиент: {s.customer} ({s.segment})\n"
            f"Рынок: {s.market}\nКомпания-пример: {s.example_company} "
            f"({c.website or c.source_url})")


def _batches[T](items: list[T], size: int) -> Iterable[list[T]]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _record(c: Candidate, **kw: object) -> Record:
    return Record(candidate=c, processed_at=now(), **kw)  # type: ignore[arg-type]


def run(cfg: Config, st: Store, *, http: httpx.Client, ask: Asker = llm.ask, limit: int | None,
        max_cost: float, log: Log, save: Callable[[Store], None] = store.save) -> RunInfo:
    info = RunInfo(started_at=now(), model=cfg.model)
    st.runs.append(info)
    cands = collect(cfg, st, http, seed=info.started_at[:10], log=log)
    if limit is not None:
        cands = cands[:limit]
    info.candidates = len(cands)
    log(f"Кандидатов: {len(cands)}")

    to_screen: list[Candidate] = []
    pending: list[Record] = []
    for c in cands:
        prev = st.records.get(c.id)
        if prev is not None and awaits_c5(prev):
            pending.append(prev)  # passed 1–4 earlier: straight to pass 2, no second pass 1
            continue
        hit = prefilter.check(c)
        if hit is None:
            to_screen.append(c)
        elif hit.criterion is None:
            st.records[c.id] = _record(c, status="excluded", decided_by="rule", note=hit.note)
        else:
            st.records[c.id] = _record(c, status="rejected", rejected_by=[hit.criterion],
                                       decided_by="rule", note=hit.note)
    ruled = len(cands) - len(to_screen) - len(pending)
    log(f"Отсеяно правилами: {ruled}, на проход 1: {len(to_screen)}, "
        f"ждут прохода 2: {len(pending)}")
    save(st)

    def spend(cost: float) -> None:
        info.cost_usd = round(info.cost_usd + cost, 4)

    # Pass 1: criteria 1–4, card fields, factors. No tools.
    with ThreadPoolExecutor(cfg.workers) as pool:
        for batch in _batches(to_screen, cfg.workers):
            if info.cost_usd >= max_cost:
                info.notes.append(f"Остановлено по лимиту ${max_cost}: проход 1 не завершён")
                break
            results = pool.map(lambda c: ask(
                system_prompt=SCREEN_PROMPT, user_message=screen_message(c), answer=Screen,
                model=cfg.model, tools=[], timeout_s=cfg.timeout_s,
                budget_usd=cfg.call_budget_usd), batch)
            for c, res in zip(batch, results, strict=True):
                spend(res.cost_usd)
                rec = _screened(c, res)
                if prev_rec := st.records.get(c.id):  # a retry: keep what was already paid
                    rec.cost_usd = round(rec.cost_usd + prev_rec.cost_usd, 4)
                st.records[c.id] = rec
                if rec.status == "passed":  # passed 1–4; on disk as unverified until pass 2
                    rec.status, rec.unclear_on = "unverified", [5]
                    rec.note = "ждёт проверки критерия 5"
                    pending.append(rec)
                log(f"  [1] {c.name[:60]}: {rec.status} {rec.rejected_by or rec.unclear_on or ''}")
            save(st)

    # Dedup before the expensive pass: one model, one check.
    pending_ids = {r.candidate.id for r in pending}
    # Only models that passed 1–4 can stand for others: a model unclear on 1–4 never reaches
    # criterion 5, and its duplicates would never be checked.
    known = {r.screen.archetype_key.lower(): rid for rid, r in st.records.items()
             if r.screen and rid not in pending_ids
             and (r.status == "passed" or (r.status == "unverified" and r.unclear_on == [5]))}
    unique: list[Record] = []
    for rec in pending:
        assert rec.screen
        dup = rank.find_duplicate(rec.screen.archetype_key, known, cfg.dedup_threshold)
        if dup:
            rec.status, rec.duplicate_of, rec.unclear_on, rec.note = "duplicate", dup, [], None
            st.records[dup].also_examples.append(rec.screen.example_company)
        else:
            known[rec.screen.archetype_key.lower()] = rec.candidate.id
            unique.append(rec)
    log(f"Повторы моделей: {len(pending) - len(unique)}, на проход 2: {len(unique)}")
    save(st)

    # Pass 2: criterion 5 with web search, then our own look at the source.
    with ThreadPoolExecutor(cfg.workers) as pool:
        for batch in _batches(unique, cfg.workers):
            if info.cost_usd >= max_cost:
                for rec in batch:
                    rec.note = "критерий 5 не проверен: остановлено по лимиту стоимости"
                continue
            results = pool.map(lambda r: ask(
                system_prompt=VERIFY_PROMPT,
                user_message=verify_message(r.candidate, r.screen), answer=Evidence,
                model=cfg.model, tools=["WebSearch"], timeout_s=cfg.timeout_s,
                budget_usd=cfg.call_budget_usd), batch)
            for rec, res in zip(batch, results, strict=True):
                spend(res.cost_usd)
                rec.cost_usd = round(rec.cost_usd + res.cost_usd, 4)
                _verified(rec, res, http, cfg.min_valuation_usd)
                log(f"  [2] {rec.candidate.name[:60]}: {rec.status}")
            save(st)

    rank.assign(list(st.records.values()), cfg.weights)
    info.finished_at = now()
    save(st)
    return info


def _screened(c: Candidate, res: llm.LLMResult) -> Record:
    if res.data is None:
        return _record(c, status="error", error=res.error, cost_usd=res.cost_usd)
    assert isinstance(res.data, Screen)
    s = res.data
    base = {"screen": s, "decided_by": "llm", "cost_usd": res.cost_usd}
    if not s.is_business_model:
        return _record(c, status="not_a_model", note="текст не про конкретную модель", **base)
    if s.cis_focused:
        return _record(c, status="excluded", note="модель для рынка СНГ — вне области", **base)
    failed, unclear = decide.screen_outcome(s)
    if failed:
        return _record(c, status="rejected", rejected_by=failed, unclear_on=unclear, **base)
    if unclear:
        return _record(c, status="unverified", unclear_on=unclear, **base)
    return _record(c, status="passed", **base)


def _verified(rec: Record, res: llm.LLMResult, http: httpx.Client, min_usd: float) -> None:
    rec.note = None
    if res.data is None:
        rec.status, rec.unclear_on, rec.error = "unverified", [5], res.error
        rec.note = ("критерий 5 не проверен: поиск упёрся в потолок расхода на одну проверку"
                    if budget_hit(rec) else "критерий 5 не проверен: ошибка модели")
        return
    assert isinstance(res.data, Evidence)
    rec.evidence = res.data
    apply_c5(rec, http, min_usd)


def apply_c5(rec: Record, http: httpx.Client, min_usd: float) -> None:
    """Check the source in code and set the final criterion-5 verdict and status."""
    assert rec.evidence is not None
    ev = rec.evidence
    rec.link = linkcheck.check(ev.source_url, ev.analog_company, http)
    rec.c5 = decide.criterion5(ev, rec.link, min_usd)
    if rec.c5.verdict == "pass":
        rec.status, rec.rejected_by, rec.unclear_on = "passed", [], []
    elif rec.c5.verdict == "fail":
        rec.status, rec.rejected_by, rec.unclear_on = "rejected", [5], []
    else:
        rec.status, rec.rejected_by, rec.unclear_on = "unverified", [], [5]


def recheck_sources(cfg: Config, st: Store, http: httpx.Client, log: Log) -> int:
    """Re-run the code-side source check for every record with evidence. No model calls."""
    changed = 0
    for rec in st.records.values():
        if rec.evidence is None or rec.status == "duplicate":
            continue
        before = (rec.status, rec.c5, rec.link)
        apply_c5(rec, http, cfg.min_valuation_usd)
        if (rec.status, rec.c5, rec.link) != before:
            changed += 1
            note = rec.link.note if rec.link else ""
            log(f"  {rec.candidate.name[:60]}: {before[0]} → {rec.status} ({note})")
    rank.assign(list(st.records.values()), cfg.weights)
    return changed
