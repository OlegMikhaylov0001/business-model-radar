import ipaddress
import json
import subprocess

import httpx
import pytest
import respx

from bmr import config, decide, linkcheck, llm, pipeline, prefilter, rank, render
from bmr.models import (
    Candidate,
    CriterionCheck,
    Evidence,
    Factor,
    Factors,
    LinkCheck,
    Screen,
    Store,
)
from bmr.sources import feeds, yc


def crit(v="pass", c="high"):
    return CriterionCheck(verdict=v, confidence=c, reason="r")


def factors(score=4):
    f = Factor(score=score, why="w")
    return Factors(time_to_mvp=f, channel=f, sales_cycle=f, payment_friction=f, regulatory=f)


def screen(key="ai-support-agent", **kw):
    base = dict(is_business_model=True, cis_focused=False, example_company="Acme",
                model_name="AI-поддержка", archetype_key=key, revenue="подписка",
                revenue_format="subscription", customer="магазины", segment="B2B",
                market="США", failure_point="канал", c1=crit(), c2=crit(), c3=crit(),
                c4=crit(), factors=factors())
    return Screen(**(base | kw))


def evidence(**kw):
    base = dict(analog_company="Acme", same_model="та же", valuation_usd=5e8,
                valuation_basis="funding_round", source_url="https://news.example/acme",
                source_title="t", source_date="2025-01-01", verdict="pass",
                confidence="high", reason="ok")
    return Evidence(**(base | kw))


def link(**kw):
    base = dict(http_status=200, reachable=True, blocked=False, mentions_company=True,
                page_date="2025-01-01", note="ok")
    return LinkCheck(**(base | kw))


CFG = config.load()


# --- criterion 5: code has the last word -------------------------------------------------

def test_c5_pass_with_live_source():
    assert decide.criterion5(evidence(), link(), 3e8).verdict == "pass"


def test_c5_no_url_is_unverified_not_pass():
    c = decide.criterion5(evidence(source_url=None), link(reachable=False), 3e8)
    assert (c.verdict, c.confidence) == ("unclear", "low")


def test_c5_dead_link_is_unverified():
    c = decide.criterion5(evidence(), link(reachable=False, http_status=404), 3e8)
    assert c.verdict == "unclear"


def test_c5_below_threshold_fails():
    assert decide.criterion5(evidence(valuation_usd=5e7), link(), 3e8).verdict == "fail"


def test_c5_blocked_site_caps_confidence():
    c = decide.criterion5(evidence(), link(reachable=False, blocked=True, http_status=403), 3e8)
    assert (c.verdict, c.confidence) == ("pass", "medium")


def test_c5_page_without_the_company_does_not_pass():
    c = decide.criterion5(evidence(), link(mentions_company=False), 3e8)
    assert (c.verdict, c.confidence) == ("unclear", "low")


# --- link check: hostile URLs never raise and never reach internal hosts ------------------

def public(host, port):
    """Like DNS for a public site; IP literals resolve to themselves, as getaddrinfo does."""
    try:
        return [str(ipaddress.ip_address(host))]
    except ValueError:
        return ["93.184.216.34"]


def test_invalid_url_does_not_raise():
    with httpx.Client() as http:
        got = linkcheck.check("http://[::1", "Acme", http, resolve=public)
    assert not got.reachable and not got.blocked


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/admin", "http://169.254.169.254/latest", "http://10.0.0.5/",
    "https://user:pw@example.com/", "https://example.com:8080/", "ftp://example.com/",
])
def test_internal_or_odd_urls_are_not_fetched(url):
    with respx.mock(assert_all_called=False) as mock, httpx.Client() as http:
        route = mock.route().respond(200)
        got = linkcheck.check(url, "Acme", http)
    assert not route.called and "не проверялась" in got.note


def test_redirect_to_internal_host_is_refused():
    def resolve(host, port):
        return ["127.0.0.1"] if host == "internal.test" else ["93.184.216.34"]

    with respx.mock() as mock, httpx.Client() as http:
        mock.get("https://news.example/a").respond(302, headers={"location": "http://internal.test/x"})
        got = linkcheck.check("https://news.example/a", "Acme", http, resolve=resolve)
    assert not got.reachable and "внутренний адрес" in got.note


def test_name_variants_split_compound_names():
    v = linkcheck.name_variants("Papergames (Infold Games) — Love and Deepspace")
    assert {"papergames", "infold games", "love and deepspace"} <= set(v)
    assert "cursor" in linkcheck.name_variants("Cognition (Devin); также Cursor (Anysphere) ~$50B")


def test_screen_outcome_splits_fail_and_unclear():
    s = screen(c2=crit("fail"), c4=crit("unclear"))
    assert decide.screen_outcome(s) == ([2], [4])


# --- ranking and dedup -------------------------------------------------------------------

def test_index_bounds():
    assert rank.index(factors(5), CFG.weights) == 100.0
    assert rank.index(factors(1), CFG.weights) == 0.0


def test_dedup_does_not_swallow_narrower_model():
    known = {"ai-agent": "x"}
    assert rank.find_duplicate("ai-agent-healthcare-billing-claims", known, 88) is None
    assert rank.find_duplicate("AI-Agent", known, 88) == "x"
    assert rank.find_duplicate("support-agent-ai", {"ai-support-agent": "y"}, 88) == "y"


# --- prefilter ---------------------------------------------------------------------------

def cand(**kw):
    base = dict(id="yc:a", source="yc", source_label="YC", source_url="https://x",
                name="A", summary="s")
    return Candidate(**(base | kw))


def test_prefilter_maps_category_to_criterion():
    assert prefilter.check(cand(category="Fintech -> Insurance")).criterion == 3
    assert prefilter.check(cand(category="Government")).criterion == 4
    assert prefilter.check(cand(category="Industrials -> Energy")).criterion == 1
    assert prefilter.check(cand(category="B2B -> Sales")) is None


def test_prefilter_excludes_cis():
    hit = prefilter.check(cand(locations="Almaty, Kazakhstan"))
    assert hit and hit.criterion is None


# --- sources -----------------------------------------------------------------------------

def test_yc_select_latest_active_batches():
    companies = [
        {"slug": f"c{i}", "name": f"C{i}", "batch": b, "status": s, "subindustry": f"B2B -> {i % 3}"}
        for i, (b, s) in enumerate([("Fall 2026", "Active"), ("Fall 2026", "Inactive"),
                                    ("Summer 2026", "Active"), ("Winter 2012", "Active")])
    ]
    got = yc.select(companies, batches=2, sample=10, skip=set(), seed="x")
    assert {c.id for c in got} == {"yc:c0", "yc:c2"}


def test_rss_drops_fund_news_but_keeps_company_news_naming_a_fund():
    xml = """<rss><channel>
      <item><title>Acme raises $50M at $1B valuation</title><link>https://techcrunch.com/a</link>
        <pubDate>Fri, 04 Dec 2026 20:51:06 +0000</pubDate><description>&lt;p&gt;Hi&lt;/p&gt;</description></item>
      <item><title>Big VC firm closes new $200M fund</title><link>https://techcrunch.com/b</link></item>
      <item><title>Gaidly raises pre-seed round led by Gama Fund</title><link>https://x.com/g</link></item>
    </channel></rss>"""
    got = feeds.parse(xml, key="tc", label="TechCrunch", sample=10, skip=set())
    assert [c.name for c in got] == ["Acme raises $50M at $1B valuation",
                                     "Gaidly raises pre-seed round led by Gama Fund"]
    assert got[0].source_date == "2026-12-04"
    assert got[0].summary == "Acme raises $50M at $1B valuation. Hi"


def test_atom_feed_product_hunt_shape():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <link rel="self" href="https://www.producthunt.com/feed"/>
      <title>Product Hunt</title>
      <entry>
        <published>2026-12-07T20:56:14-08:00</published>
        <link rel="alternate" type="text/html"
              href="https://www.producthunt.com/products/x?utm_campaign=a&amp;utm_source=b"/>
        <title>Exaflop</title>
        <content type="html">&lt;p&gt;Launch a swarm of coding agents.&lt;/p&gt;
          &lt;p&gt;&lt;a href="https://x"&gt;Discussion&lt;/a&gt; | &lt;a href="https://y"&gt;Link&lt;/a&gt;&lt;/p&gt;</content>
      </entry>
    </feed>"""
    [c] = feeds.parse(xml, key="ph", label="Product Hunt", sample=10, skip=set())
    assert c.source_url == "https://www.producthunt.com/products/x"
    assert c.id.startswith("ph:") and c.source == "ph" and c.source_label == "Product Hunt"
    assert c.source_date == "2026-12-07"
    assert c.summary == "Exaflop. Launch a swarm of coding agents."
    assert feeds.parse(xml, key="ph", label="PH", sample=10, skip={c.id}) == []


def test_old_techcrunch_ids_stay_stable():
    """Records from before the generic parser must still be skipped, not checked again."""
    import hashlib
    link = "https://techcrunch.com/2026/12/04/acme/"
    xml = f"<rss><channel><item><title>Acme</title><link>{link}</link></item></channel></rss>"
    [c] = feeds.parse(xml, key="tc", label="TechCrunch", sample=1, skip=set())
    assert c.id == "tc:" + hashlib.sha1(link.encode()).hexdigest()[:12]


# --- llm wrapper -------------------------------------------------------------------------

def test_strict_schema_is_flat_and_closed():
    schema = llm.strict_schema(Screen)
    assert "$defs" not in json.dumps(schema)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(Screen.model_fields)


def test_ask_parses_structured_output():
    def runner(cmd, **kw):
        out = {"is_error": False, "total_cost_usd": 0.01,
               "structured_output": screen().model_dump()}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")

    res = llm.ask(system_prompt="s", user_message="u", answer=Screen, model="m", tools=[],
                  timeout_s=1, runner=runner)
    assert res.error is None and res.cost_usd == 0.01


def test_ask_reports_cli_error_without_echoing_result():
    def runner(cmd, **kw):
        out = {"is_error": True, "terminal_reason": "api_error", "result": "SECRET"}
        return subprocess.CompletedProcess(cmd, 1, json.dumps(out), "")

    res = llm.ask(system_prompt="s", user_message="u", answer=Screen, model="m", tools=[],
                  timeout_s=1, runner=runner)
    assert res.data is None and "SECRET" not in (res.error or "")


# --- page --------------------------------------------------------------------------------

def test_safe_url_blocks_javascript():
    assert render.safe_url("javascript:alert(1)") == ""
    assert render.safe_url("https://ok") == "https://ok"


# --- end to end with fakes ---------------------------------------------------------------

@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    """Tests never resolve real hostnames; every host counts as public."""
    monkeypatch.setattr(linkcheck, "_resolve", public)


@pytest.fixture
def mocked_web():
    yc_data = [
        {"slug": "good", "name": "Good", "batch": "Fall 2026", "status": "Active",
         "subindustry": "B2B -> Sales", "one_liner": "AI SDR", "url": "https://yc/good"},
        {"slug": "twin", "name": "Twin", "batch": "Fall 2026", "status": "Active",
         "subindustry": "B2B -> Marketing", "one_liner": "AI SDR too", "url": "https://yc/twin"},
        {"slug": "ins", "name": "Ins", "batch": "Fall 2026", "status": "Active",
         "subindustry": "Fintech -> Insurance", "url": "https://yc/ins"},
        {"slug": "once", "name": "Once", "batch": "Fall 2026", "status": "Active",
         "subindustry": "Consumer", "url": "https://yc/once"},
    ]
    with respx.mock(assert_all_called=False) as mock:
        mock.get(yc.URL).respond(json=yc_data)
        for f in CFG.sources.feeds:
            mock.get(f.url).respond(text="<rss><channel></channel></rss>")
        mock.get("https://news.example/acme").respond(
            text='<meta property="article:published_time" content="2025-02-03T00:00">Acme $1B')
        yield


def fake_ask(*, answer, user_message, **kw):
    if answer is Screen:
        if "Once" in user_message:
            s = screen("one-time-app", c2=crit("fail"))
        else:
            s = screen("ai-sdr-outbound")  # Good and Twin are the same model
        return llm.LLMResult(s, 0.01, None)
    return llm.LLMResult(evidence(), 0.05, None)


def test_pipeline_end_to_end(mocked_web, tmp_path):
    st = Store()
    with httpx.Client() as http:
        info = pipeline.run(CFG, st, http=http, ask=fake_ask, limit=None, max_cost=5,
                            log=lambda _: None, save=lambda _: None)
    by = {rid: r for rid, r in st.records.items()}
    assert by["yc:ins"].status == "rejected" and by["yc:ins"].decided_by == "rule"
    assert by["yc:once"].rejected_by == [2]
    statuses = sorted(by[i].status for i in ("yc:good", "yc:twin"))
    assert statuses == ["duplicate", "passed"]
    winner = next(r for r in by.values() if r.status == "passed")
    assert winner.rank == 1 and winner.link and winner.link.page_date == "2025-02-03"
    assert winner.also_examples == ["Acme"]
    assert info.cost_usd == pytest.approx(0.08)
    out = render.render(st, CFG, out=tmp_path / "index.html")
    html = out.read_text()
    assert "AI-поддержка" in html and "https://news.example/acme" in html


def test_pipeline_cost_limit_leaves_unverified(mocked_web):
    st = Store()
    with httpx.Client() as http:
        pipeline.run(CFG, st, http=http, ask=fake_ask, limit=None, max_cost=0.0,
                     log=lambda _: None, save=lambda _: None)
    assert not any(r.status == "passed" for r in st.records.values())


def test_unfinished_records_are_retried_first(mocked_web):
    st = Store()
    with httpx.Client() as http:
        pipeline.run(CFG, st, http=http, ask=fake_ask, limit=None, max_cost=0.0,
                     log=lambda _: None, save=lambda _: None)
        pending = [rid for rid, r in st.records.items() if pipeline.needs_retry(r)]
        assert pending == []  # max_cost=0 stops pass 1 before any record exists
        st.records["yc:good"] = pipeline._record(
            st.records["yc:ins"].candidate.model_copy(update={"id": "yc:good"}),
            status="unverified", unclear_on=[5], screen=screen())
        got = pipeline.collect(CFG, st, http, seed="x", log=lambda _: None)
    assert got[0].id == "yc:good" and sum(c.id == "yc:good" for c in got) == 1


def test_record_waiting_for_c5_skips_pass_1(mocked_web):
    st = Store()
    cand_good = yc.to_candidate({"slug": "good", "name": "Good", "batch": "Fall 2026",
                                 "url": "https://yc/good"})
    st.records["yc:good"] = pipeline._record(cand_good, status="unverified", unclear_on=[5],
                                             screen=screen("ai-sdr-outbound"), cost_usd=0.01)
    calls = []

    def ask(*, answer, **kw):
        calls.append((answer, kw["user_message"]))
        return fake_ask(answer=answer, **kw)

    with httpx.Client() as http:
        pipeline.run(CFG, st, http=http, ask=ask, limit=1, max_cost=5,
                     log=lambda _: None, save=lambda _: None)
    assert [a for a, _ in calls] == [Evidence]
    assert st.records["yc:good"].status == "passed"


def test_model_unclear_on_1_to_4_is_not_a_dedup_base(mocked_web):
    st = Store()
    old = cand(id="yc:old", name="Old")
    st.records["yc:old"] = pipeline._record(old, status="unverified", unclear_on=[2],
                                            screen=screen("ai-sdr-outbound"))
    with httpx.Client() as http:
        pipeline.run(CFG, st, http=http, ask=fake_ask, limit=None, max_cost=5,
                     log=lambda _: None, save=lambda _: None)
    assert "passed" in {st.records[i].status for i in ("yc:good", "yc:twin")}


def test_ask_retries_garbled_output_once():
    outputs = iter(["not json", json.dumps({"is_error": False, "total_cost_usd": 0.02,
                                            "structured_output": screen().model_dump()})])

    def runner(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, next(outputs), "")

    res = llm.ask(system_prompt="s", user_message="u", answer=Screen, model="m", tools=[],
                  timeout_s=1, runner=runner)
    assert res.error is None and res.data is not None


# --- per-call budget ---------------------------------------------------------------------

def test_budget_flag_reaches_cli():
    cmd = llm.build_command(model="m", system_prompt="s", schema={}, tools=[], budget_usd=0.3)
    assert cmd[cmd.index("--max-budget-usd") + 1] == "0.3"
    assert "--max-budget-usd" not in llm.build_command(model="m", system_prompt="s",
                                                       schema={}, tools=[])


def test_budget_exhausted_search_is_not_retried():
    rec = pipeline._record(
        Candidate(id="yc:x", source="yc", source_label="YC", source_url="https://y/x",
                  name="X", summary="s"),
        status="unverified", unclear_on=[5], screen=screen())
    assert pipeline.needs_retry(rec)  # criterion 5 never checked: try again
    rec.error = "claude error: budget_exhausted"
    assert not pipeline.needs_retry(rec)  # same ceiling would stop it again
