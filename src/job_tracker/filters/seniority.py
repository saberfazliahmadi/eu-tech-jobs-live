"""Priority-ordered seniority cascade (title first, ATS hint as fallback)."""

from __future__ import annotations

import re

from job_tracker.filters.language import strip_gender_suffixes
from job_tracker.models import SeniorityLevel


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


_ROLE = r"(?:engineer|developer|scientist|analyst|architect|programmer|researcher|designer)"
_TECH = (
    r"(?:software|data|ml|machine\s+learning|ai|backend|back[\s-]end|frontend|front[\s-]end|"
    r"full[\s-]?stack|qa|devops|cloud|security|platform|mobile|ios|android|research)"
)

# Strict priority order: the first matching level wins.
TITLE_RULES: list[tuple[SeniorityLevel, re.Pattern[str]]] = [
    (
        "Intern / Working Student",
        _rx(
            r"\b(?:working\s+student|werkstudent(?:in)?|hiwi|student\s+assistant|"
            r"studentische\s+hilfskraft|student\s+(?:job|worker|developer|engineer)|"
            r"intern|interns|internship|internships|co[\s-]?op|apprentice(?:ship)?|trainee|"
            r"(?:master|bachelor)(?:'?s)?\s+thesis|thesis|abschlussarbeit|"
            r"praktikum|praktikant(?:in)?|stagiaire|summer\s+student)\b"
        ),
    ),
    (
        "Manager / Director",
        _rx(
            r"\b(?:engineering\s+manager|(?:software|data|ml|ai|qa|it|platform|security|"
            r"development|delivery|analytics|infrastructure|devops|mobile|backend|frontend|"
            r"research|engineering)\s+(?:engineering\s+)?manager|manager(?:,)?\s+(?:of\s+)?"
            r"(?:software\s+|data\s+|ml\s+)?engineering|head\s+of|director|\bvp\b|"
            r"vice\s+president|\bcto\b|\bcio\b|\bciso\b|chief\s+\w+\s+officer|"
            r"team\s*lead(?:er)?|group\s+lead|tech(?:nical)?\s+lead\s+manager|\btlm\b|"
            # any other "manager" (e.g. "Senior Manager, Data and AI Platform"), except
            # individual-contributor program/release managers
            r"(?<!program\s)(?<!programme\s)(?<!release\s)manager)\b"
        ),
    ),
    (
        "Staff / Principal / Lead",
        _rx(
            r"\b(?:staff|principal|distinguished|fellow|architect|tech(?:nical)?\s+lead|"
            r"founding\s+(?:engineer|developer|ml|ai|data|software)|lead|"
            r"l[678]|ic[567]|e[67])\b"
        ),
    ),
    ("Senior", _rx(r"\b(?:senior|sr\.?|snr|iii|level\s*3|l5|ic4|e5)(?!\w)")),
    (
        "Junior / New Grad",
        _rx(
            r"\b(?:junior|jr\.?|entry[\s-]level|new\s+grad(?:uate)?|graduate\s+(?:"
            + _ROLE
            + r"|program(?:me)?|scheme|software|data|ml)|early[\s-]career|"
            r"associate\s+" + _TECH + r"?\s*" + _ROLE + r"|" + _ROLE + r"\s+i(?!\w|\s*i)|"
            r"\bl3\b|ic[12]\b|e3\b)(?!\w)"
        ),
    ),
    (
        "Mid-Level",
        _rx(
            r"\b(?:mid[\s-]?level|mid[\s-]senior|intermediate|medior|regular|confirmed|"
            + _ROLE
            + r"\s+ii(?!\w|\s*i)|\bii\b|level\s*2|l4|ic3|e4)(?!\w)"
        ),
    ),
]

HINT_MAP: dict[str, SeniorityLevel] = {
    # SmartRecruiters (LinkedIn-style experience levels)
    "internship": "Intern / Working Student",
    "entry level": "Junior / New Grad",
    "associate": "Mid-Level",
    "mid-senior level": "Senior",
    "director": "Manager / Director",
    "executive": "Manager / Director",
    # Personio
    "student": "Intern / Working Student",
    "entry-level": "Junior / New Grad",
    # "experienced" (Personio) is deliberately unmapped: it does not pin a level.
}


def seniority_from_title(title: str) -> SeniorityLevel:
    text = strip_gender_suffixes(title)
    for level, pattern in TITLE_RULES:
        if pattern.search(text):
            return level
    return "Unspecified"


def classify_seniority(title: str, seniority_hint: str | None = None) -> SeniorityLevel:
    """Title cascade first; the ATS hint is used only when the title says nothing."""
    level = seniority_from_title(title)
    if level != "Unspecified":
        return level
    if seniority_hint:
        return HINT_MAP.get(" ".join(seniority_hint.casefold().split()), "Unspecified")
    return "Unspecified"
