"""RSS and Atom feeds: startup news and launch lists (TechCrunch, Product Hunt, BetaList, ...).

Which feeds and how many items from each is set in config/radar.yaml.
"""

import hashlib
import html
import re
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from xml.etree.ElementTree import Element

import httpx
from defusedxml import ElementTree

from bmr.models import Candidate

# News about investors, not about a business: no model to check.
_NOT_A_COMPANY = re.compile(
    r"\b(fund|funds|VC firm|venture firm|investors?|Ventures (files|raises|closes))\b", re.I
)
# "Acme raises $3M led by Gama Fund": the fund is only the investor, the news is about Acme.
_INVESTOR_TAIL = re.compile(r"\b(led by|from|backed by|with participation)\b.*", re.I)
_TAG = re.compile(r"<[^>]+>")
# Feed boilerplate around the description.
_BOILERPLATE = re.compile(
    r"\b(Discussion\s*\|\s*Link|View startup|The post .* appeared first on .*)$"
)
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _text(raw: str | None) -> str:
    text = re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", raw or ""))).strip()
    return _BOILERPLATE.sub("", text).strip()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el: Element, *names: str) -> Element | None:
    for name in names:
        for c in el:
            if _local(c.tag) == name:
                return c
    return None


def _child_text(el: Element, *names: str) -> str | None:
    c = _child(el, *names)
    return c.text if c is not None else None


def _link(el: Element) -> str:
    """RSS: <link>url</link>. Atom: <link rel="alternate" href="url"/>."""
    for c in el:
        if _local(c.tag) != "link":
            continue
        if (c.text or "").strip():
            return c.text.strip()
        if c.get("href") and c.get("rel", "alternate") == "alternate":
            return c.get("href", "").strip()
    return ""


def _clean_url(url: str) -> str:
    """Drop utm_* tracking so the same item keeps the same id and a readable link."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if not k.startswith("utm_")]
    return urlunsplit(parts._replace(query=urlencode(query)))


def _date(el: Element) -> str | None:
    raw = (_child_text(el, "pubDate", "published", "updated") or "").strip()
    if m := _ISO_DATE.match(raw):
        return m.group(0)
    try:
        return parsedate_to_datetime(raw).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def fetch(client: httpx.Client, url: str) -> str:
    resp = client.get(url, timeout=30, headers={"User-Agent": "business-model-radar/0.1"})
    resp.raise_for_status()
    return resp.text


def parse(xml: str, *, key: str, label: str, sample: int, skip: set[str]) -> list[Candidate]:
    root = ElementTree.fromstring(xml)
    out: list[Candidate] = []
    for item in root.iter():
        if _local(item.tag) not in ("item", "entry"):
            continue
        title = _text(_child_text(item, "title"))
        link = _clean_url(_link(item))
        if (not title or not link.startswith("https://")
                or _NOT_A_COMPANY.search(_INVESTOR_TAIL.sub("", title))):
            continue
        cid = f"{key}:" + hashlib.sha1(link.encode()).hexdigest()[:12]
        if cid in skip:
            continue
        body = _text(_child_text(item, "description", "summary", "content"))
        out.append(Candidate(
            id=cid, source=key, source_label=label, source_url=link,
            source_date=_date(item), name=title[:200],
            summary=f"{title}. {body}"[:3000],
        ))
        if len(out) >= sample:
            break
    return out
