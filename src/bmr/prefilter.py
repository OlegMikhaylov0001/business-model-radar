"""Cheap deterministic rejections before any paid call. Each rule names the criterion it hits."""

import re
from dataclasses import dataclass

from bmr.models import Candidate


@dataclass(frozen=True)
class RuleHit:
    criterion: int | None  # None = excluded from the study (CIS), not a criterion failure
    note: str


# YC subindustry/industry prefix → (criterion, why). Order matters: first match wins.
_CATEGORY_RULES: list[tuple[str, int, str]] = [
    ("Government", 4, "категория каталога «Government» — госсервис"),
    ("Fintech -> Insurance", 3, "страхование — берём на себя страховой риск"),
    ("Fintech -> Credit and Lending", 3, "кредитование — берём на себя кредитный риск"),
    ("Fintech -> Banking and Exchange", 3, "банкинг/обмен — хранение чужих денег, лицензия"),
    ("Fintech -> Asset Management", 4, "управление активами — по сути трейдинг"),
    ("Industrials", 1, "производство/железо — не полностью онлайн"),
    ("Consumer -> Consumer Electronics", 1, "электроника — физический продукт, не онлайн"),
    ("Healthcare -> Drug Discovery and Delivery", 1, "лекарства — нужны лицензии и испытания"),
    ("Healthcare -> Therapeutics", 1, "терапия — нужны лицензии и испытания"),
    ("Healthcare -> Medical Devices", 1, "медизделия — сертификация, не онлайн"),
    ("Healthcare -> Diagnostics", 1, "диагностика — лаборатория и лицензия"),
    ("Healthcare -> Industrial Bio", 1, "биотех — лаборатория, не онлайн"),
    ("Real Estate and Construction -> Construction", 1, "стройка — офлайн-работы"),
]

# CIS members (by the customer's «кроме СНГ»). Open question: market vs. origin — see README.
_CIS = re.compile(
    r"\b(Russia|Moscow|Saint Petersburg|Belarus|Minsk|Kazakhstan|Almaty|Astana|Kyrgyzstan|"
    r"Bishkek|Uzbekistan|Tashkent|Tajikistan|Dushanbe|Armenia|Yerevan|Azerbaijan|Baku|"
    r"Moldova|Chisinau|Turkmenistan)\b",
    re.I,
)


def check(c: Candidate) -> RuleHit | None:
    if c.locations and _CIS.search(c.locations):
        return RuleHit(None, f"компания из СНГ ({c.locations}) — вне области поиска")
    category = c.category or ""
    for prefix, criterion, why in _CATEGORY_RULES:
        if category.startswith(prefix):
            return RuleHit(criterion, f"{why} (правило по категории каталога: {category})")
    return None
