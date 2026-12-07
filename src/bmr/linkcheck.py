"""Check the criterion-5 source in code: is the page alive, does it name the company, its date.

The URL comes from a model that read untrusted search results, so it is treated as hostile:
only public http(s) hosts on standard ports, redirects followed by hand and re-checked, and
nothing here ever raises into the pipeline.
"""

import ipaddress
import re
import socket
from collections.abc import Callable
from urllib.parse import urljoin, urlsplit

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
_REDIRECTS = {301, 302, 303, 307, 308}
_MAX_REDIRECTS = 5
_SUFFIX = re.compile(r"\b(inc|llc|ltd|corp|gmbh|co|plc|sa|ag)\.?$", re.I)
_SPLIT = re.compile(r"\s*(?:\(|\)|;|,|/|[—–]|\s-\s|\bтакже\b|\balso\b)\s*", re.I)

Resolver = Callable[[str, int], list[str]]


def _resolve(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    return [str(info[4][0]).split("%")[0] for info in infos]


def unsafe_reason(url: str, resolve: Resolver | None = None) -> str | None:
    """None if the URL points at a public http(s) host on a standard port, else why not."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return "некорректный адрес"
    if parts.scheme not in ("http", "https"):
        return "не http(s)"
    if parts.username or parts.password:
        return "адрес с логином"
    if not parts.hostname:
        return "нет хоста"
    if port not in (None, 80, 443):
        return "нестандартный порт"
    try:
        default_port = 443 if parts.scheme == "https" else 80
        addresses = (resolve or _resolve)(parts.hostname, port or default_port)
    except (OSError, UnicodeError, ValueError):
        return "домен не найден"
    try:
        if not addresses or not all(ipaddress.ip_address(a).is_global for a in addresses):
            return "внутренний адрес"
    except ValueError:
        return "некорректный адрес"
    return None


def page_date(html: str) -> str | None:
    for rx in (_META_DATE, _JSONLD_DATE, _TIME_TAG):
        if m := rx.search(html):
            return m.group(1)
    return None


def name_variants(company: str) -> list[str]:
    """«Papergames (Infold Games) — Love and Deepspace» → papergames, infold games, ..."""
    out: set[str] = set()
    for part in [company, *_SPLIT.split(company)]:
        name = _SUFFIX.sub("", part.strip(" .~$")).strip(" .,")
        if len(name) >= 3 and not re.fullmatch(r"[\d.,\s$~млрдbnBM]+", name):
            out.add(name.lower())
    return sorted(out)


def _fail(note: str, *, status: int | None = None, blocked: bool = False) -> LinkCheck:
    return LinkCheck(http_status=status, reachable=False, blocked=blocked,
                     mentions_company=None, page_date=None, note=note)


def check(url: str | None, company: str, client: httpx.Client,
          resolve: Resolver | None = None) -> LinkCheck:
    if not url:
        return _fail("ссылки нет")
    try:
        for _ in range(_MAX_REDIRECTS + 1):
            if reason := unsafe_reason(url, resolve):
                return _fail(f"ссылка не проверялась: {reason}")
            resp = client.get(url, timeout=20, follow_redirects=False,
                              headers={"User-Agent": _UA})
            location = resp.headers.get("location")
            if resp.status_code in _REDIRECTS and location:
                url = urljoin(url, location)
                continue
            break
        else:
            return _fail("слишком много перенаправлений")
    except Exception as exc:  # noqa: BLE001 — a bad URL must never stop the run
        return _fail(f"не открылась ({type(exc).__name__})")
    status = resp.status_code
    if status in (401, 402, 403, 429, 451):
        return _fail(f"сайт не пускает робота (HTTP {status}) — проверить вручную",
                     status=status, blocked=True)
    if status >= 300:
        return _fail(f"мёртвая ссылка (HTTP {status})", status=status)
    text = resp.text[:2_000_000]
    lowered = text.lower()
    variants = name_variants(company) if company else []
    mentions = any(v in lowered for v in variants) if variants else None
    date = page_date(text)
    note = "страница открылась"
    note += ", компания упомянута" if mentions else ", компания на странице не найдена"
    note += f", дата на странице {date}" if date else ", даты в разметке нет"
    return LinkCheck(http_status=status, reachable=True, blocked=False,
                     mentions_company=mentions, page_date=date, note=note)
