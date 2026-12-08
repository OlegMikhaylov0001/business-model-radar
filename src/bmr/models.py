"""Data shapes: what sources produce, what the model answers, what is stored and rendered."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Verdict = Literal["pass", "fail", "unclear"]
Confidence = Literal["high", "medium", "low"]
Status = Literal[
    "passed", "rejected", "unverified", "duplicate", "not_a_model", "excluded", "error"
]

CRITERIA: dict[int, str] = {
    1: "Законно и полностью онлайн, без своей лицензии до первого клиента",
    2: "Деньги повторяются: подписка или комиссия с регулярных операций",
    3: "Не берём на себя кредит, страховку или хранение чужих денег",
    4: "Не трейдинг и не госсервис",
    5: "Есть компания с такой моделью порядка $300M+",
}


class Candidate(BaseModel):
    id: str  # "yc:<slug>" or "<feed key>:<hash of the link>"
    source: str  # "yc" or the feed key ("tc", "ph", ...); old records say "techcrunch"
    source_label: str
    source_url: str
    source_date: str | None = None  # YYYY-MM-DD
    name: str
    website: str | None = None
    summary: str
    category: str | None = None
    locations: str | None = None


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CriterionCheck(_Strict):
    verdict: Verdict
    confidence: Confidence
    reason: str = Field(max_length=600)


class Factor(_Strict):
    score: int = Field(ge=1, le=5)
    why: str = Field(max_length=400)


class Factors(_Strict):
    time_to_mvp: Factor
    channel: Factor
    sales_cycle: Factor
    payment_friction: Factor
    regulatory: Factor


class Screen(_Strict):
    """Pass 1 answer (no tools)."""

    is_business_model: bool
    cis_focused: bool
    example_company: str = Field(max_length=200)
    model_name: str = Field(max_length=200)
    archetype_key: str = Field(max_length=120)
    revenue: str = Field(max_length=600)
    revenue_format: Literal[
        "subscription", "usage", "transaction_commission", "marketplace_commission",
        "one_time", "ads", "other",
    ]
    customer: str = Field(max_length=400)
    segment: Literal["B2B", "B2C", "B2B2C"]
    market: str = Field(max_length=300)
    failure_point: str = Field(max_length=600)
    c1: CriterionCheck
    c2: CriterionCheck
    c3: CriterionCheck
    c4: CriterionCheck
    factors: Factors


class Evidence(_Strict):
    """Pass 2 answer (WebSearch only)."""

    analog_company: str = Field(max_length=200)
    same_model: str = Field(max_length=600)
    valuation_usd: float | None
    valuation_basis: Literal[
        "funding_round", "public_market_cap", "acquisition", "press_estimate", "none"
    ]
    source_url: str | None
    source_title: str | None = Field(default=None, max_length=300)
    source_date: str | None
    verdict: Verdict
    confidence: Confidence
    reason: str = Field(max_length=600)


class LinkCheck(BaseModel):
    http_status: int | None
    reachable: bool  # 2xx/3xx
    blocked: bool  # 401/403/429: site refuses robots, not a dead link
    mentions_company: bool | None
    page_date: str | None
    note: str


class Record(BaseModel):
    candidate: Candidate
    status: Status
    rejected_by: list[int] = []
    unclear_on: list[int] = []
    decided_by: Literal["rule", "llm"] | None = None
    note: str | None = None
    screen: Screen | None = None
    evidence: Evidence | None = None
    link: LinkCheck | None = None
    c5: CriterionCheck | None = None
    duplicate_of: str | None = None
    also_examples: list[str] = []
    index: float | None = None
    rank: int | None = None
    rank_why: str | None = None
    cost_usd: float = 0.0
    processed_at: str
    error: str | None = None


class RunInfo(BaseModel):
    started_at: str
    finished_at: str | None = None
    candidates: int = 0
    cost_usd: float = 0.0
    model: str = ""
    notes: list[str] = []


class Store(BaseModel):
    records: dict[str, Record] = {}
    runs: list[RunInfo] = []
