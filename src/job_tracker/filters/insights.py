"""Posting X-Ray: deterministic facts extracted from a job description held in memory.

Only *derived* metadata is returned (a formatted salary range, enums, canonical tags) —
never description text. Everything is regex/dictionary based, so results are fast,
reproducible and unit-testable offline.

The tech-tag taxonomy is shared with the browser: :func:`taxonomy_payload` is written to
``docs/data/taxonomy.json`` and evaluated by ``docs/skills.js`` with the same patterns.
Patterns therefore use only syntax that behaves identically in Python ``re`` and
JavaScript ``RegExp`` (explicit ASCII classes, fixed-width lookbehind, ``i`` flag only).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

MAX_TECH_TAGS = 8
MIN_DESCRIPTION_CHARS = 80

# --- Tech taxonomy ---------------------------------------------------------------------------

_L = r"(?<![A-Za-z0-9_+#.-])"  # left boundary (no word char, +, #, ., -)
_R = r"(?![A-Za-z0-9_+#-])"  # right boundary


@dataclass(frozen=True, slots=True)
class TagRule:
    tag: str
    patterns: tuple[tuple[str, str], ...]  # (regex source, flags) — flags "" or "i"
    requires: tuple[tuple[str, str], ...] = ()  # at least one must also match the text


def _p(source: str, flags: str = "i") -> tuple[str, str]:
    return (source, flags)


TAXONOMY: tuple[TagRule, ...] = (
    TagRule("Python", (_p(_L + r"python" + _R),)),
    TagRule("TypeScript", (_p(_L + r"typescript" + _R),)),
    TagRule("JavaScript", (_p(_L + r"(?:javascript|ecmascript)" + _R),)),
    TagRule(
        "Go",
        (
            _p(_L + r"golang" + _R),
            # Capitalised "Go" only in list / technical position, never "go" or "Go-to-Market".
            _p(r"(?<=[,/(] )Go" + _R, ""),
            _p(r"(?<=[,/(])Go" + _R, ""),
            _p(
                _L + r"Go(?= ?[,/)]| and | or | \(| developer| engineer| backend| services"
                r"| microservices| programming| code| 1\.[0-9]| Engineer| Developer| Backend"
                r"| Services| Programming| Microservices)",
                "",
            ),
        ),
    ),
    TagRule("Rust", (_p(_L + r"rust" + _R),)),
    TagRule("Java", (_p(_L + r"java" + _R),)),
    TagRule("Kotlin", (_p(_L + r"kotlin" + _R),)),
    TagRule("C++", (_p(r"(?<![A-Za-z0-9_+#])c\+\+(?![A-Za-z0-9_+#])"),)),
    TagRule("C#", (_p(r"(?<![A-Za-z0-9_+#])(?:c#|csharp|c-sharp)(?![A-Za-z0-9_#])"),)),
    TagRule("PHP", (_p(_L + r"php" + _R),)),
    TagRule("Ruby", (_p(_L + r"ruby" + _R), _p(_L + r"Rails" + _R, ""))),
    TagRule(
        "Swift",
        (_p(_L + r"(?:SwiftUI|Swift)" + _R, ""),),
        requires=(_p(_L + r"(?:ios|xcode|swiftui|apple|mobile|macos)" + _R),),
    ),
    TagRule("Scala", (_p(_L + r"scala" + _R),)),
    TagRule("SQL", (_p(_L + r"(?:sql|t-sql)" + _R),)),
    TagRule("PyTorch", (_p(_L + r"pytorch" + _R),)),
    TagRule("TensorFlow", (_p(_L + r"(?:tensorflow|keras)" + _R),)),
    TagRule("LLM", (_p(_L + r"(?:llms?|large language models?)" + _R),)),
    TagRule("RAG", (_p(_L + r"RAG" + _R, ""), _p(_L + r"retrieval[- ]augmented" + _R))),
    TagRule("NLP", (_p(_L + r"NLP" + _R, ""), _p(_L + r"natural language processing" + _R))),
    TagRule("Computer Vision", (_p(_L + r"computer vision" + _R),)),
    TagRule("MLOps", (_p(_L + r"(?:mlops|ml ops)" + _R),)),
    TagRule("LangChain", (_p(_L + r"(?:langchain|langgraph)" + _R),)),
    TagRule("Scikit-learn", (_p(_L + r"(?:scikit-learn|scikit learn|sklearn)" + _R),)),
    TagRule("CUDA", (_p(_L + r"CUDA" + _R, ""),)),
    TagRule("React", (_p(_L + r"(?:React|ReactJS|React\.js)" + _R, ""),)),
    TagRule("Next.js", (_p(_L + r"next\.?js" + _R),)),
    TagRule("Vue", (_p(_L + r"(?:Vue|Vue\.js|VueJS|Nuxt)" + _R, ""),)),
    TagRule("Angular", (_p(_L + r"(?:Angular|AngularJS)" + _R, ""),)),
    TagRule("Node.js", (_p(_L + r"(?:node\.js|nodejs)" + _R),)),
    TagRule("FastAPI", (_p(_L + r"fastapi" + _R),)),
    TagRule("Django", (_p(_L + r"django" + _R),)),
    TagRule(
        "Spring",
        (_p(_L + r"Spring(?: Boot)?" + _R, ""),),
        requires=(_p(_L + r"(?:java|kotlin)" + _R),),
    ),
    TagRule("Laravel", (_p(_L + r"laravel" + _R),)),
    TagRule("GraphQL", (_p(_L + r"graphql" + _R),)),
    TagRule("PostgreSQL", (_p(_L + r"(?:postgresql|postgres)" + _R),)),
    TagRule("Redis", (_p(_L + r"redis" + _R),)),
    TagRule("Kafka", (_p(_L + r"kafka" + _R),)),
    TagRule(
        "Spark",
        (_p(_L + r"(?:Spark|PySpark|Apache Spark)" + _R, ""),),
        requires=(_p(_L + r"(?:data|sql|databricks|hadoop|etl|pipelines?|scala|python)" + _R),),
    ),
    TagRule("dbt", (_p(_L + r"dbt" + _R),)),
    TagRule("Airflow", (_p(_L + r"airflow" + _R),)),
    TagRule("Snowflake", (_p(_L + r"snowflake" + _R),)),
    TagRule("Databricks", (_p(_L + r"databricks" + _R),)),
    TagRule("ClickHouse", (_p(_L + r"clickhouse" + _R),)),
    TagRule("Docker", (_p(_L + r"docker" + _R),)),
    TagRule("Kubernetes", (_p(_L + r"(?:kubernetes|k8s)" + _R),)),
    TagRule("Terraform", (_p(_L + r"terraform" + _R),)),
    TagRule("AWS", (_p(_L + r"AWS" + _R, ""), _p(_L + r"amazon web services" + _R))),
    TagRule("GCP", (_p(_L + r"GCP" + _R, ""), _p(_L + r"google cloud(?: platform)?" + _R))),
    TagRule("Azure", (_p(_L + r"Azure" + _R, ""),)),
    TagRule("Linux", (_p(_L + r"linux" + _R),)),
    TagRule(
        "CI/CD",
        (_p(_L + r"ci ?/ ?cd" + _R), _p(_L + r"continuous (?:integration|delivery)" + _R)),
    ),
    TagRule(
        "ROS",
        (_p(_L + r"ROS2?" + _R, ""),),
        requires=(_p(_L + r"(?:robot|robots|robotics|autonomous)" + _R),),
    ),
    TagRule(
        "Embedded",
        (
            _p(_L + r"embedded (?:systems?|software|c|c\+\+|linux|development|engineering)" + _R),
            _p(_L + r"(?:firmware|rtos|microcontrollers?)" + _R),
        ),
    ),
    TagRule("iOS", (_p(_L + r"iOS" + _R, ""),)),
    TagRule("Android", (_p(_L + r"android" + _R),)),
    TagRule(
        "Security",
        (
            _p(
                _L + r"(?:application security|appsec|cyber ?security|information security|"
                r"infosec|devsecops|cloud security|network security|product security|"
                r"security engineer(?:ing)?|penetration test(?:ing)?|threat modell?ing)" + _R
            ),
        ),
    ),
)
CANONICAL_TAGS: tuple[str, ...] = tuple(rule.tag for rule in TAXONOMY)
_TAG_ORDER = {tag: i for i, tag in enumerate(CANONICAL_TAGS)}


def _compile(source: str, flags: str) -> re.Pattern[str]:
    return re.compile(source, re.IGNORECASE if "i" in flags else 0)


# Cheap lowercase substring pre-check: a rule's regexes only run when one of its hints occurs
# in the text (every pattern contains at least one hint, verified by a unit test). This keeps
# the scan of ~6 KB descriptions fast without changing results.
HINTS: dict[str, tuple[str, ...]] = {
    "JavaScript": ("javascript", "ecmascript"), "C#": ("c#", "csharp", "c-sharp"),
    "Ruby": ("ruby", "rails"), "TensorFlow": ("tensorflow", "keras"),
    "LLM": ("llm", "large language"), "RAG": ("rag", "retrieval"),
    "NLP": ("nlp", "natural language"), "MLOps": ("mlops", "ml ops"),
    "LangChain": ("langchain", "langgraph"), "Scikit-learn": ("scikit", "sklearn"),
    "Next.js": ("next",), "Vue": ("vue", "nuxt"), "Node.js": ("node",),
    "PostgreSQL": ("postgres",), "Kubernetes": ("kubernetes", "k8s"),
    "AWS": ("aws", "amazon web services"), "GCP": ("gcp", "google cloud"),
    "CI/CD": ("ci/", "ci /", "continuous"), "Embedded": ("embedded", "firmware", "rtos",
    "microcontroller"), "Security": ("security", "appsec", "infosec", "devsecops",
    "penetration", "threat model"), "Go": ("go",), "SQL": ("sql",),
}  # fmt: skip


def hints_for(tag: str) -> tuple[str, ...]:
    return HINTS.get(tag, (tag.casefold(),))


_COMPILED = [
    (
        rule.tag,
        hints_for(rule.tag),
        [_compile(s, f) for s, f in rule.patterns],
        [_compile(s, f) for s, f in rule.requires],
    )
    for rule in TAXONOMY
]


def tag_counts(text: str | None) -> Counter[str]:
    """Number of mentions per canonical tag in ``text`` (context rules applied)."""
    counts: Counter[str] = Counter()
    if not text:
        return counts
    lowered = text.casefold()
    for tag, hints, patterns, requires in _COMPILED:
        if not any(h in lowered for h in hints):
            continue
        hits = sum(len(p.findall(text)) for p in patterns)
        if hits and (not requires or any(r.search(text) for r in requires)):
            counts[tag] = hits
    return counts


def match_tags(text: str | None) -> list[str]:
    """All canonical tags present in ``text``, in taxonomy order (used for CV parity)."""
    found = tag_counts(text)
    return [tag for tag in CANONICAL_TAGS if tag in found]


def extract_tech_tags(title: str, description: str | None, limit: int = MAX_TECH_TAGS) -> list[str]:
    """Rank: tags in the title first, then by mention count, then taxonomy priority."""
    in_title = tag_counts(title)
    in_body = tag_counts(description)
    tags = set(in_title) | set(in_body)
    ranked = sorted(tags, key=lambda t: (t not in in_title, -in_body.get(t, 0), _TAG_ORDER[t]))
    return ranked[:limit]


def taxonomy_payload() -> dict[str, Any]:
    """JSON-serialisable taxonomy for ``docs/data/taxonomy.json`` (browser matcher)."""
    return {
        "version": 1,
        "max_tags_per_job": MAX_TECH_TAGS,
        "tags": [
            {
                "tag": rule.tag,
                "patterns": [{"source": s, "flags": f} for s, f in rule.patterns],
                "requires": [{"source": s, "flags": f} for s, f in rule.requires],
            }
            for rule in TAXONOMY
        ],
    }


# --- Salary ----------------------------------------------------------------------------------

_CURRENCY_ALIASES = {
    "€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR",
    "£": "GBP", "gbp": "GBP",
    "chf": "CHF", "sek": "SEK", "dkk": "DKK", "nok": "NOK", "pln": "PLN", "zł": "PLN", "zl": "PLN",
}  # fmt: skip
_SYMBOL = {"EUR": "€", "GBP": "£"}
_CUR = r"(?:€|£|EUR|GBP|CHF|SEK|DKK|NOK|PLN|zł)"
_NUM = r"\d{1,3}(?:[.,  ']\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_SALARY_RANGE = re.compile(
    rf"(?P<c1>{_CUR})?\s?(?P<a>{_NUM})\s?(?P<k1>[kK])?\s?(?P<c1b>{_CUR})?"
    r"\s*(?:-|–|—|to|bis)\s*"
    rf"(?P<c2>{_CUR})?\s?(?P<b>{_NUM})\s?(?P<k2>[kK])?(?![0-9])\s?(?P<c2b>{_CUR})?",
    re.IGNORECASE,
)
_PERIODS = (
    ("hour", re.compile(r"^\s*(?:/\s?(?:hour|hr|h)\b|per hour|an hour|hourly|p\.?h\.?\b)", re.I)),
    ("day", re.compile(r"^\s*(?:/\s?day\b|per day|a day|daily|day rate)", re.I)),
    (
        "month",
        re.compile(
            r"^\s*(?:/\s?(?:month|mo)\b|per month|a month|monthly|p\.?m\.?\b|brutto monatlich)",
            re.I,
        ),
    ),  # noqa: E501
    (
        "year",
        re.compile(
            r"^\s*(?:/\s?(?:year|yr|annum)\b|per (?:year|annum)|a year|annually|yearly"
            r"|p\.?a\.?(?![a-z])|annual|gross per year)",
            re.I,
        ),
    ),  # noqa: E501
)
_NON_PAY_WORDS = (
    r"equity|stock|options?|rsus?|bonus(?:es)?|sign[- ]?on|signing|relocation|budget|allowance|"
    r"stipend|raised|funding|series [a-e]|valuation|revenue|arr|turnover|customers|users|"
    r"employees|people|merchants|transactions|countries|years?|million|billion|m|bn"
)
# The range itself describes something other than base pay ("€50-80M in funding", "€10-20k
# relocation budget"), judged by the first word after it or the words just before it.
_NOT_BASE_AFTER = re.compile(rf"^\s*(?:in |of |worth of |of the )?(?:{_NON_PAY_WORDS})\b", re.I)
_NOT_BASE_BEFORE = re.compile(
    r"(?:equity|stock|options|rsus?|bonus|sign[- ]?on|signing|relocation|budget|allowance|"
    r"stipend|raised|funding|series [a-e]|valuation|revenue|arr|turnover)\b[^.\d]{0,25}$",
    re.I,
)
_BOUNDS: dict[str, dict[str, tuple[float, float]]] = {
    "year": {"EUR": (15_000, 500_000), "GBP": (15_000, 500_000), "CHF": (15_000, 500_000),
             "PLN": (60_000, 1_200_000), "DKK": (120_000, 2_500_000),
             "SEK": (200_000, 3_000_000), "NOK": (200_000, 3_000_000)},
    "month": {"EUR": (1_000, 40_000), "GBP": (1_000, 40_000), "CHF": (1_000, 40_000),
              "PLN": (3_000, 100_000), "DKK": (10_000, 200_000),
              "SEK": (15_000, 250_000), "NOK": (15_000, 250_000)},
    "day": {"EUR": (100, 3_000), "GBP": (100, 3_000), "CHF": (100, 3_000),
            "PLN": (300, 12_000), "DKK": (800, 25_000), "SEK": (1_000, 30_000),
            "NOK": (1_000, 30_000)},
    "hour": {"EUR": (10, 300), "GBP": (10, 300), "CHF": (15, 350), "PLN": (30, 1_200),
             "DKK": (100, 3_000), "SEK": (100, 3_000), "NOK": (100, 3_000)},
}  # fmt: skip
_MAX_RATIO = 3.5
_PERIOD_BEFORE = (
    ("hour", re.compile(r"(?:hourly|per hour|hour(?:ly)? rate)", re.I)),
    ("day", re.compile(r"(?:daily|per day|day rate)", re.I)),
    ("month", re.compile(r"(?:monthly|per month|a month)", re.I)),
    ("year", re.compile(r"(?:annual|annually|yearly|per year|per annum)", re.I)),
)


def _currency(*tokens: str | None) -> str | None:
    for token in tokens:
        if token:
            return _CURRENCY_ALIASES.get(token.casefold(), token.upper())
    return None


def _number(text: str, k: str | None) -> float | None:
    raw = text.replace(" ", "").replace(" ", "").replace(" ", "").replace("'", "")
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", raw):
        value = float(re.sub(r"[.,]", "", raw))
    elif re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+[.,]\d{1,2}", raw):
        value = float(re.sub(r"[.,]", "", raw[:-3]) + "." + raw[-2:].lstrip(".,"))
    elif re.fullmatch(r"\d+(?:[.,]\d{1,2})?", raw):
        value = float(raw.replace(",", "."))
    else:
        return None
    return value * 1000 if k else value


def _fmt_amount(value: float, period: str) -> str:
    if period in {"year", "month"} and value >= 1000:
        thousands = value / 1000
        return f"{thousands:,.0f}K" if thousands == int(thousands) else f"{thousands:,.1f}K"
    return f"{value:,.0f}" if value == int(value) else f"{value:,.2f}"


def format_salary(low: float, high: float, currency: str, period: str) -> str:
    symbol = _SYMBOL.get(currency)
    a, b = _fmt_amount(low, period), _fmt_amount(high, period)
    span = (
        (f"{symbol}{a} – {symbol}{b}" if symbol else f"{currency} {a} – {b}")
        if a != b
        else (f"{symbol}{a}" if symbol else f"{currency} {a}")
    )
    return f"{span} / {period}"


def extract_salary(description: str | None) -> str | None:
    """First plausible base-salary *range* stated in the posting, formatted; else None.

    Precision-first: requires a currency, a range, plausible currency-specific bounds,
    ``min <= max <= 3.5 * min``, and an explicit period for monthly/daily/hourly pay.
    Ranges next to equity / bonus / funding / headcount wording are ignored, and postings
    listing several distinct ranges (per level / per location) are treated as ambiguous.
    """
    if not description:
        return None
    found: list[tuple[float, float, str, str]] = []
    for match in _SALARY_RANGE.finditer(description):
        currency = _currency(match["c1"], match["c1b"], match["c2"], match["c2b"])
        if currency is None:
            continue
        k_low, k_high = match["k1"], match["k2"]
        low = _number(match["a"], k_low)
        high = _number(match["b"], k_high)
        if low is None or high is None:
            continue
        if k_high and not k_low and low < 1000:  # "70-90k"
            low *= 1000
        before = description[max(0, match.start() - 60) : match.start()]
        after = description[match.end() : match.end() + 40]
        if _NOT_BASE_AFTER.search(after) or _NOT_BASE_BEFORE.search(before):
            continue
        period = next((name for name, rx in _PERIODS if rx.search(after)), None)
        if period is None:
            period = next((name for name, rx in _PERIOD_BEFORE if rx.search(before[-45:])), None)
        if period is None:
            lo_bound, hi_bound = _BOUNDS["year"].get(currency, (0, 0))
            looks_annual = lo_bound <= low and high <= hi_bound
            if not looks_annual:
                continue
            period = "year"  # unperioded ranges count only inside annual bounds
        bounds = _BOUNDS[period].get(currency)
        if bounds is None:
            continue
        lo_bound, hi_bound = bounds
        if not (lo_bound <= low <= high <= hi_bound and high <= low * _MAX_RATIO):
            continue
        candidate = (low, high, currency, period)
        if candidate not in found:
            found.append(candidate)
    # Several distinct ranges usually mean per-level or per-location bands: picking one
    # would misstate the pay for this role, so only an unambiguous single range is used.
    if len(found) != 1:
        return None
    return format_salary(*found[0])


# --- Visa & relocation -------------------------------------------------------------------------

_NEGATION = re.compile(
    r"\b(?:not|no|unable|cannot|can't|can not|don't|doesn't|won't|without|unfortunately|"
    r"isn't|aren't|nor)\b",
    re.IGNORECASE,
)
_VISA_NEGATIVE = re.compile(
    r"(?:unable|not able|cannot|can't|can not|do not|don't|does not|doesn't|will not|won't|"
    r"are not in a position|is not possible) (?:to )?(?:currently )?(?:offer |provide |support |"
    r"give )?(?:any )?(?:visa |work[- ]permit |immigration )?sponsor"
    r"|no (?:visa |work[- ]permit |immigration )?sponsorship"
    r"|without (?:the need for )?(?:visa |work[- ]permit )?sponsorship"
    r"|sponsorship (?:is |will )?(?:not|unavailable|isn't)(?: be)?"
    r"(?: available| offered| possible| provided)?"
    r"|(?:must|need to|should) (?:already )?(?:have|hold|possess) (?:the |a |an )?"
    r"(?:valid |existing |full |unrestricted |current )?(?:eu |eea |uk |german |swiss )?"
    r"(?:right to work|work permit|work authori[sz]ation|residence permit)"
    r"|(?:unable to|cannot|can't|can not|do not|don't|does not|doesn't|will not|won't) "
    r"(?:help|assist|support|offer|provide)[^.]{0,40}\b(?:visas?|work permits?)\b"
    r"|(?:valid |existing )?(?:eu |eea |uk )?(?:work permit|right to work|work authori[sz]ation) "
    r"(?:is )?(?:required|mandatory|needed)"
    r"|must be (?:legally )?(?:eligible|authori[sz]ed|entitled|allowed) to work in",
    re.IGNORECASE,
)
_VISA_POSITIVE = re.compile(
    r"visa sponsorship|sponsor(?:ing|s)? (?:your |a |the |work |employment )?(?:work )?visas?"
    r"|work[- ]permit sponsorship|sponsor(?:ing|s)? (?:your )?work permits?|visa support"
    r"|visa assistance|immigration support|(?:eu )?blue card",
    re.IGNORECASE,
)
_RELOCATION_NEGATIVE = re.compile(
    r"no relocation|relocation (?:is |will )?(?:not|isn't)(?: be)?"
    r"(?: offered| provided| available| supported| possible)"
    r"|(?:unable|cannot|can't|can not|do not|don't|does not|doesn't|will not|won't) (?:to )?"
    r"(?:offer|provide|support|cover|help|assist)[^.]{0,40}\brelocat",
    re.IGNORECASE,
)
_RELOCATION_POSITIVE = re.compile(
    r"relocation (?:package|assistance|support|budget|bonus|allowance|help|costs?)"
    r"|help (?:you )?(?:with )?(?:your )?relocat|support (?:you )?(?:with|for) (?:your )?relocation"
    r"|(?:cover|pay for) (?:your )?relocation|relocation is (?:offered|provided|supported)",
    re.IGNORECASE,
)
NEGATION_WINDOW = 60
# Every visa pattern (positive or negative) contains at least one of these substrings.
_VISA_KEYWORDS = (
    "visa",
    "sponsor",
    "blue card",
    "work permit",
    "work-permit",
    "right to work",
    "authoris",
    "authoriz",
    "eligible to work",
    "entitled to work",
    "allowed to work",
    "residence permit",
    "immigration",
)


_BOUNDARY = re.compile(r"[.!?\n;•]")


def _positive_without_negation(text: str, pattern: re.Pattern[str]) -> bool:
    """True if a match exists whose same-sentence 60-char prefix contains no negation."""
    for match in pattern.finditer(text):
        before = text[max(0, match.start() - NEGATION_WINDOW) : match.start()]
        breaks = list(_BOUNDARY.finditer(before))
        if breaks:
            before = before[breaks[-1].end() :]
        if not _NEGATION.search(before):
            return True
    return False


def extract_visa_and_relocation(description: str | None) -> tuple[str, bool | None]:
    """Per-posting evidence. Negative statements always win over positive ones."""
    if not description:
        return "unknown", None
    # Phrases never span sentence boundaries, so whole-text passes are equivalent to a
    # per-sentence scan (and much faster on long descriptions).
    lowered = description.casefold()
    visa = "unknown"
    if any(k in lowered for k in _VISA_KEYWORDS):
        negative = bool(_VISA_NEGATIVE.search(description))
        positive = _positive_without_negation(description, _VISA_POSITIVE)
        if negative and positive:
            visa = "unknown"  # conditional / mixed statement: never claim either way
        elif negative:
            visa = "not_offered"
        elif positive:
            visa = "offered"
    relocation: bool | None = None
    if "relocat" not in lowered:
        pass
    elif _RELOCATION_NEGATIVE.search(description):
        relocation = False
    elif _positive_without_negation(description, _RELOCATION_POSITIVE):
        relocation = True
    return visa, relocation


# --- Public API --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PostingInsights:
    salary_range: str | None = None
    visa_evidence: str = "unknown"
    relocation_support: bool | None = None
    has_description: bool = False
    tech_tags: list[str] = field(default_factory=list)


def has_usable_description(description: str | None) -> bool:
    return bool(description) and len(description.strip()) >= MIN_DESCRIPTION_CHARS


def extract_insights(title: str, description: str | None) -> PostingInsights:
    usable = has_usable_description(description)
    body = description if usable else None
    visa, relocation = extract_visa_and_relocation(body)
    return PostingInsights(
        salary_range=extract_salary(body),
        visa_evidence=visa,
        relocation_support=relocation,
        has_description=usable,
        tech_tags=extract_tech_tags(title, body),
    )
