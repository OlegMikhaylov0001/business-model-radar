"""Check the criterion-5 source in code: is the page alive, does it name the company, its date."""

import re

import httpx

from bmr.models import LinkCheck

_META_DATE = re.compile(
    r"""<meta[^>]+(?:property|name|itemprop)=["'](?:article:published_time|datePublished|"""
    r"""pubdate|publish-date|date|og:published_time|parsely-pub-date)["'][^>]*"""
    r"""content=["'](\d{4}-\d{2}-\d{2})""",
    re.I,
)
_JSONLD_DATE = re.compile(r'"datePublished"\s*:\s*"(\d{4}-\d{2}-\d{2})')
_TIME_TAG = re.compile(r"<time[^>]+datetime=[\"'](\d{4}-\d{2}-\d{2})", re.I)
_UA = "Mozilla/5.0 (compatible; business-model-radar/0.1; +source-check)"


def page_date(html: str) -> str | None:
    for rx in (_META_DATE, _JSONLD_DATE, _TIME_TAG):
        if m := rx.search(html):
            return m.group(1)
    return None


def _name_variants(company: str) -> list[str]:
    base = re.sub(r"\b(inc|llc|ltd|corp|gmbh|co)\.?$", "", company.strip(), flags=re.I).strip()
    return [v.lower() for v in {company.strip(), base} if len(v) >= 3]


def check(url: str | None, company: str, client: httpx.Client) -> LinkCheck:
    if not url or not url.startswith(("http://", "https://")):
        return LinkCheck(http_status=None, reachable=False, blocked=False,
                         mentions_company=None, page_date=None, note="ссылки нет")
    try:
        resp = client.get(url, timeout=20, follow_redirects=True, headers={"User-Agent": _UA})
    except httpx.HTTPError as exc:
        return LinkCheck(http_status=None, reachable=False, blocked=False, mentions_company=None,
                         page_date=None, note=f"не открылась ({type(exc).__name__})")
    status = resp.status_code
    if status in (401, 402, 403, 429, 451):
        return LinkCheck(http_status=status, reachable=False, blocked=True,
                         mentions_company=None, page_date=None,
                         note=f"сайт не пускает робота (HTTP {status}) — проверить вручную")
    if status >= 400:
        return LinkCheck(http_status=status, reachable=False, blocked=False,
                         mentions_company=None, page_date=None,
                         note=f"мёртвая ссылка (HTTP {status})")
    text = resp.text[:2_000_000]
    lowered = text.lower()
    mentions = any(v in lowered for v in _name_variants(company)) if company else None
    date = page_date(text)
    note = "страница открылась"
    note += ", компания упомянута" if mentions else ", компания на странице не найдена"
    note += f", дата на странице {date}" if date else ", даты в разметке нет"
    return LinkCheck(http_status=status, reachable=True, blocked=False,
                     mentions_company=mentions, page_date=date, note=note)
