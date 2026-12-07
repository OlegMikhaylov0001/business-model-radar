"""TechCrunch startups RSS: funding news, often with a valuation in the text."""

import hashlib
import html
import re
from email.utils import parsedate_to_datetime

import httpx
from defusedxml import ElementTree

from bmr.models import Candidate

URL = "https://techcrunch.com/category/startups/feed/"
# News about investors, not about a business: no model to check.
_NOT_A_COMPANY = re.compile(
    r"\b(fund|funds|VC firm|venture firm|investors?|Ventures (files|raises|closes))\b", re.I
)
_TAG = re.compile(r"<[^>]+>")


def _text(raw: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", raw or ""))).strip()


def fetch(client: httpx.Client) -> str:
    resp = client.get(URL, timeout=30, headers={"User-Agent": "business-model-radar/0.1"})
    resp.raise_for_status()
    return resp.text


def parse(xml: str, *, sample: int, skip: set[str]) -> list[Candidate]:
    root = ElementTree.fromstring(xml)
    out: list[Candidate] = []
    for item in root.iter("item"):
        title = _text(item.findtext("title"))
        link = (item.findtext("link") or "").strip()
        if not title or not link.startswith("https://") or _NOT_A_COMPANY.search(title):
            continue
        cid = "tc:" + hashlib.sha1(link.encode()).hexdigest()[:12]
        if cid in skip:
            continue
        try:
            date = parsedate_to_datetime(item.findtext("pubDate") or "").strftime("%Y-%m-%d")
        except (TypeError, ValueError):
            date = None
        out.append(Candidate(
            id=cid, source="techcrunch", source_label="TechCrunch", source_url=link,
            source_date=date, name=title[:200],
            summary=f"{title}. {_text(item.findtext('description'))}"[:3000],
        ))
        if len(out) >= sample:
            break
    return out
