"""Deterministic 3-layer English-friendly gate (no language-detection libraries).

* Layer A - title hard blacklist: non-English job nouns / function words, plus explicit
  "<language> speaking" requirements in the title.
* Layer B - title stopword count: catches remaining German/French/Dutch/Spanish/Italian
  titles built from several non-English function words.
* Layer C - description scan (when the ATS already returned one): mandatory local-language
  requirements, with a negation/bonus window guard so "German is a plus" never rejects;
  and a function-word density check for descriptions written in another language.

German gender suffixes such as ``(m/w/d)`` or ``(all genders)`` and the bilingual
``Working Student / Werkstudent`` never cause a rejection on their own.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

# Gender markers only (m/w/d, f/m/x, w/m/div., all genders, gn*). Deliberately excludes
# "h" so the French "(H/F)" marker survives for Layer A, and never matches "(AI/ML)".
_G = r"(?:[mwfdx]|div\.?|divers|inter|nb)"
GENDER_SUFFIX = re.compile(
    rf"[\(\[]\s*(?:all\s+genders?|alle\s+geschlechter|gn\*?|{_G}(?:\s*[/|,]\s*{_G}){{1,3}})"
    r"\s*[\)\]]"
    rf"|(?<!\w){_G}(?:\s*/\s*{_G}){{2,3}}(?!\w)",
    re.IGNORECASE,
)

# German compounds embed the job noun (Softwareentwickler, Fachinformatiker), so these
# match as substrings of a word rather than as whole words.
_GERMAN_STEMS = [
    "entwickler", "entwicklung", "informatiker", "ingenieur", "sachbearbeiter",
    "projektleiter", "projektleitung", "berater", "beratung", "mitarbeiter", "ausbildung",
    "praktikant", "praktikum", "pflichtpraktikum", "techniker", "kaufmann", "kauffrau",
    "verwaltung", "leitung", "fachkraft", "elektroniker", "mechaniker",
    "betreuer", "verkauf", "vertrieb", "kundenservice", "buchhalter", "werkstudentin",
    "abteilung", "stellvertret",
]  # fmt: skip
_WHOLE_WORDS = [
    # German
    "duales studium", "gesucht", "bereich", "schwerpunkt", "minijob", "teilzeit", "vollzeit",
    # French
    "developpeur", "développeur", "développeuse", "ingénieur", "ingenieure", "ingénieure",
    "alternance", "alternant", "alternante", "stagiaire", "chef de projet", "chargé",
    "chargée", "responsable", "technicien", "technicienne", "commerciale", "referent", "referentin",
    "apprenti", "apprentie", "conseiller", "conseillère", "comptable", "juriste",
    # Dutch
    "ontwikkelaar", "beheerder", "medewerker", "adviseur", "stagiair", "vacature",
    "afstudeerstage", "werkvoorbereider",
    # Spanish / Portuguese
    "desarrollador", "desarrolladora", "ingeniero", "ingeniera", "programador",
    "programadora", "becario", "becaria", "prácticas", "practicas", "técnico", "técnica",
    "analista", "desenvolvedor", "engenheiro", "engenheira", "estágio", "estagiário",
    "advogado", "agente",
    # Italian
    "sviluppatore", "sviluppatrice", "ingegnere", "tirocinio", "stagista", "tirocinante",
    "responsabile",
    # Nordic
    "utvecklare", "systemutvecklare", "ingenjör", "säljare", "innesäljare", "sommarjobb",
    "udvikler", "utvikler", "ingeniør", "konsulent",
    # Polish
    "programista", "inżynier", "specjalista", "starszy", "młodszy", "kierownik",
    # Function words that never appear in English job titles
    "für", "und", "mit", "oder", "pour", "avec", "chez", "voor", "met",
]  # fmt: skip

_STEM_RE = re.compile(r"\w*(?:" + "|".join(_GERMAN_STEMS) + r")\w*", re.IGNORECASE)
_WORD_RE = re.compile(
    r"(?<!\w)(?:"
    + "|".join(re.escape(w) for w in sorted(_WHOLE_WORDS, key=len, reverse=True))
    + r")(?!\w)",
    re.IGNORECASE,
)
_FR_GENDER = re.compile(r"(?<!\w)[hf]\s*/\s*[hf](?:\s*/\s*[xn])?(?!\w)", re.IGNORECASE)
# French "stage" = internship; English "early-stage" / "growth stage" are fine.
_STAGE = re.compile(
    r"(?<!early[\s-])(?<!later[\s-])(?<!late[\s-])(?<!seed[\s-])(?<!growth[\s-])"
    r"(?<!multi[\s-])(?<!next[\s-])\bstage\b(?![\s-]?(?:startup|company|venture|fund))",
    re.IGNORECASE,
)
_LANGUAGES = (
    r"german|french|dutch|flemish|italian|spanish|swedish|danish|norwegian|finnish|polish|"
    r"czech|portuguese|greek|hungarian|romanian|turkish|arabic|mandarin|cantonese|chinese|"
    r"japanese|korean|russian|ukrainian|hebrew|hindi|nordic|scandinavian|dach"
)
_SPEAKING = re.compile(
    rf"\b(?:{_LANGUAGES})(?:\s*(?:&|and|/|,|or)\s*(?:{_LANGUAGES}|english))*"
    r"[\s-]+(?:speaking|speaker|speakers|native)\b|\bc1\+?\s+(?:" + _LANGUAGES + r")\b"
    r"|\b(?:fluent|native)\s+(?:" + _LANGUAGES + r")\b",
    re.IGNORECASE,
)

# Layer B: function words of other languages that are NOT also common English title words.
_FOREIGN_STOPWORDS = {
    # de
    "der", "die", "das", "den", "dem", "des", "ein", "eine", "einer", "einen", "im", "zum",
    "zur", "bei", "von", "auf", "als", "aus", "nach", "wir", "sie", "ihre", "unser",
    # fr
    "le", "la", "les", "du", "pour", "et", "au", "aux", "un", "une", "sur", "en",
    # nl
    "het", "een", "van", "bij", "naar", "ons",
    # es / pt
    "el", "los", "las", "del", "para", "con", "y", "una", "em", "do", "da", "dos",
    "de", "e",
    # it
    "il", "lo", "gli", "dei", "della", "delle", "di", "per",
}  # fmt: skip
_TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)

# Layer C: mandatory language requirements in descriptions.
_LANG_C = r"german|french|dutch|flemish|italian|spanish|swedish|danish|norwegian|finnish|polish|czech|portuguese"  # noqa: E501
_REQUIREMENT_PATTERNS = [
    re.compile(
        rf"\b(?:fluent|fluency\s+in|native|native[\s-]level|business[\s-]?fluent|"
        rf"business[\s-]level|proficient|proficiency\s+in|mandatory|required|excellent|"
        rf"strong|very\s+good|c1|c2|b2\+?)\s+(?:command\s+of\s+|knowledge\s+of\s+|level\s+)?"
        rf"(?:in\s+)?(?:written\s+and\s+spoken\s+|spoken\s+and\s+written\s+)?(?:{_LANG_C})\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:{_LANG_C})\s+(?:language\s+)?(?:skills\s+)?(?:is\s+|are\s+)?(?:\(\s*)?"
        r"(?:required|mandatory|essential|a\s+must|must|c1|c2|b2|fluent|fluency|native)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bfließend(?:e|es|en)?\s+deutsch", re.IGNORECASE),
    re.compile(r"\bverhandlungssicher(?:e|es|en)?\s+deutsch", re.IGNORECASE),
    re.compile(r"\bsehr\s+gute\s+deutsch(?:kenntnisse|-|\s+und)", re.IGNORECASE),
    re.compile(r"\bdeutsch\s*(?:auf\s+)?(?:c1|c2|muttersprach)", re.IGNORECASE),
    re.compile(r"\bmaîtrise\s+(?:parfaite\s+)?du\s+français", re.IGNORECASE),
    re.compile(r"\bfrançais\s+(?:courant|natif|obligatoire|indispensable)", re.IGNORECASE),
    re.compile(r"\bvloeiend\s+nederlands|\bnederlands\s+(?:is\s+)?vereist", re.IGNORECASE),
]
_SOFTENERS = re.compile(
    r"\b(?:is\s+a\s+(?:big\s+|huge\s+|strong\s+)?plus|a\s+(?:big\s+|huge\s+)?plus|nice[\s-]to[\s-]have|"
    r"bonus|optional|not\s+(?:required|mandatory|necessary|a\s+must)|advantage|advantageous|"
    r"preferred|preferable|desirable|helpful|beneficial|welcome|appreciated|kein\s+muss|"
    r"von\s+vorteil|wünschenswert|un\s+plus|un\s+atout|est\s+un\s+plus|no\s+need)",
    re.IGNORECASE,
)
_SENTENCE_BREAK = re.compile(r"[.!?;\n•]")
WINDOW = 60
_ANCHOR_SPAN = 80
_LANGUAGE_ANCHOR = re.compile(
    # no trailing \b: compounds such as "Deutschkenntnisse" must still anchor
    rf"\b(?:{_LANG_C}|deutsch|français|francais|nederlands)\w*",
    re.IGNORECASE,
)

# Description written in another language: function-word density vs English.
_EN_FUNCTION = {
    "the", "and", "to", "of", "a", "in", "you", "we", "with", "for", "our", "is", "are",
    "your", "will", "on", "as", "be", "that", "this", "an", "or", "have",
}  # fmt: skip
_FOREIGN_FUNCTION = {
    "und", "der", "die", "das", "mit", "für", "wir", "sie", "ist", "bei", "zu", "ein", "eine",
    "dich", "du", "deine", "unser", "unsere", "nicht", "auch", "et", "le", "la", "les", "des",
    "pour", "vous", "nous", "avec", "une", "est", "dans", "sur", "het", "een", "voor", "je",
    "wij", "jij", "bent", "y", "el", "los", "las", "para", "con", "il", "della", "che",
    "och", "att", "är", "vi", "som", "på",
}  # fmt: skip


_MAX_RATIO_CHARS = 6000


@dataclass(frozen=True, slots=True)
class LanguageVerdict:
    ok: bool
    reason: str | None = None


def strip_gender_suffixes(title: str) -> str:
    return " ".join(GENDER_SUFFIX.sub(" ", title).split())


def _title_blacklist(title: str) -> str | None:
    match = _STEM_RE.search(title) or _WORD_RE.search(title)
    if match:
        return f"non-English title term '{match.group(0)}'"
    match = _FR_GENDER.search(title)
    if match:
        return f"French gender marker '{match.group(0)}'"
    match = _STAGE.search(title)
    if match:
        return "French 'stage' (internship) in title"
    match = _SPEAKING.search(title)
    if match:
        return f"local language required by title '{match.group(0)}'"
    return None


def _title_stopwords(title: str) -> str | None:
    tokens = [t.casefold() for t in _TOKEN.findall(title)]
    hits = [t for t in tokens if t in _FOREIGN_STOPWORDS]
    if len(hits) >= 2:
        return f"non-English stopwords in title {hits}"
    return None


def _window(text: str, start: int, end: int) -> str:
    """Up to WINDOW chars around a match, clipped to the sentence containing it."""
    before = text[max(0, start - WINDOW) : start]
    after = text[end : end + WINDOW]
    breaks = list(_SENTENCE_BREAK.finditer(before))
    if breaks:
        before = before[breaks[-1].end() :]
    brk = _SENTENCE_BREAK.search(after)
    if brk:
        after = after[: brk.start()]
    return f"{before}{text[start:end]}{after}"


def find_mandatory_language(description: str) -> str | None:
    """Return the first mandatory local-language requirement not softened nearby.

    For speed, the requirement patterns only run on short snippets around each mention of
    a language name (every pattern contains one), not on the whole description.
    """
    for anchor in _LANGUAGE_ANCHOR.finditer(description):
        lo = max(0, anchor.start() - _ANCHOR_SPAN)
        snippet = description[lo : anchor.end() + _ANCHOR_SPAN]
        for pattern in _REQUIREMENT_PATTERNS:
            for match in pattern.finditer(snippet):
                start, end = lo + match.start(), lo + match.end()
                if not (start <= anchor.start() and anchor.end() <= end):
                    continue  # belongs to another anchor
                if _SOFTENERS.search(_window(description, start, end)):
                    continue
                return match.group(0)
    return None


def description_language_ratio(description: str) -> tuple[int, int]:
    """(foreign function-word hits, English function-word hits)."""
    counts = Counter(_TOKEN.findall(description[:_MAX_RATIO_CHARS].casefold()))
    foreign = sum(counts[w] for w in _FOREIGN_FUNCTION)
    english = sum(counts[w] for w in _EN_FUNCTION)
    return foreign, english


def check_english_friendly(title: str, description: str | None = None) -> LanguageVerdict:
    """Run layers A, B and C. ``ok=False`` carries a human-readable reason."""
    clean_title = strip_gender_suffixes(title)
    for layer in (_title_blacklist, _title_stopwords):
        reason = layer(clean_title)
        if reason:
            return LanguageVerdict(False, reason)
    if description:
        requirement = find_mandatory_language(description)
        if requirement:
            return LanguageVerdict(False, f"mandatory local language '{requirement}'")
        foreign, english = description_language_ratio(description)
        if foreign >= 20 and foreign > english:
            return LanguageVerdict(
                False, f"description not in English ({foreign} vs {english} function words)"
            )
    return LanguageVerdict(True)
