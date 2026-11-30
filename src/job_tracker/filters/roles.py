"""Precision-first Tech & AI role classifier (title-based, deterministic).

1. Non-tech functions (sales, marketing, HR, finance, legal, support, ops...) are rejected
   unless the title is unambiguously an engineering/data/AI role
   (``Data Engineer - Finance``, ``Software Engineer, Growth Marketing``).
2. Remaining titles are matched against category rules in strict priority order;
   the first match wins. No match means "not a tech role" (``None``).
"""

from __future__ import annotations

import re

from job_tracker.filters.language import strip_gender_suffixes
from job_tracker.models import RoleCategory


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


_ROLE_NOUN = (
    r"(?:engineer(?:ing)?|developer|dev|scientist|architect|analyst|programmer|researcher)s?"
)

# Titles that are unambiguously engineering/data/AI even if a non-tech word appears.
_STRONG_TECH = _rx(
    r"\b(?:software|data|back[\s-]?end|front[\s-]?end|full[\s-]?stack|ml|machine\s+learning|"
    r"ai|devops|platform|cloud|security|mobile|ios|android|qa|test\s+automation|"
    r"infrastructure|embedded|firmware|analytics|systems?|web|python|java|golang|go|"
    r"typescript|javascript|react|node(?:\.?js)?|database|research|applied|forward[\s-]deployed|"
    r"site\s+reliability|bi|integration|automation)\s+" + _ROLE_NOUN + r"\b"
    r"|\b(?:software|data|ml|ai|backend|frontend|platform|cloud|security)\s+\w+\s+"
    r"(?:engineer|developer|scientist)s?\b"
    r"|\bit\s+(?:operations|infrastructure|systems|administrator|engineer)\b"
    r"|\b(?:engineering\s+manager|head\s+of\s+engineering|sre|sdet|devops|mlops)\b"
    r"|\bmember\s+of\s+technical\s+staff\b|\bdata\s+scien(?:ce|tist)\b"
)

_NON_TECH = _rx(
    r"\b(?:account\s+(?:manager|executive|director|management|lead)|business\s+develop(?:ment|er)|"
    r"\bbdr\b|\bsdr\b|sales|selling|presales|pre-sales|marketing|growth\s+marketer|recruit(?:er|ing|ment)|"
    r"talent\s+(?:acquisition|partner|sourcer|manager)|sourcer|people\s+(?:operations|ops|partner|"
    r"business\s+partner|team|manager|lead|experience)|\bhr\b|human\s+resources|legal|counsel|"
    r"lawyer|paralegal|attorney|finance|financial|accounting|accountant|accounts\s+(?:payable|"
    r"receivable)|controller|controlling|payroll|\btax\b|auditor|\baudit\b|treasury|procurement|"
    r"purchasing|\bbuyer\b|supply\s+chain|logistics\s+(?:manager|coordinator|specialist)|"
    r"operations\s+(?:manager|specialist|associate|coordinator|agent|executive|analyst|lead|"
    r"team\s+lead|intern)|(?:business|sales|revenue|marketing|people|banking|card|afc|"
    r"payment|partner|fleet|store|retail|field|service|delivery|customer)\s+operations|"
    r"document\s+manager|customer\s+(?:support|success|service|care|experience|journey)|"
    r"support\s+(?:agent|specialist|representative|associate|engineer|analyst)|"
    r"technical\s+support|helpdesk|help\s+desk|service\s+desk|warehouse|picker|packer|driver|"
    r"courier|retail|store|shop|office\s+manager|executive\s+assistant|personal\s+assistant|"
    r"receptionist|copywriter|content\s+(?:writer|manager|creator|marketing|strateg\w*|"
    r"designer|editor)|editor|journalist|brand\s+(?:manager|designer|lead)|community\s+"
    r"(?:manager|relation\w*|lead)|social\s+media|public\s+relations|\bpr\b|communications|"
    r"event(?:s)?\s+(?:manager|coordinator|supplier)|partner(?:ship)?s?\s+manager|alliance\s+"
    r"manager|channel\s+manager|country\s+manager|general\s+manager|compliance|\brisk\b|fraud|"
    r"\baml\b|\bkyc\b|underwrit\w*|actuar\w*|insurance|claims|loss\s+handler|collections|"
    r"credit|investment|investor|portfolio|trader|strategist|strategy|chief\s+of\s+staff|"
    r"founders?\s+associate|consultant|implementation\s+manager|onboarding|trainer|teacher|"
    r"tutor|coach|nurse|carer|care\s+(?:assistant|worker)|therapist|clinical|medical|"
    r"pharmac\w*|physician|doctor|chef|cook|technician|mechanic|installer|electrician|"
    r"operator|cleaner|security\s+guard|product\s+(?:manager|owner|marketing|lead|director|"
    r"designer|specialist|ops|operations)|project\s+(?:manager|coordinator|lead)|"
    r"(?<!technical\s)program(?:me)?\s+manager|scrum\s+master|agile\s+coach|designer|"
    r"\bux\b(?!\s+engineer)|\bui\b(?!\s+(?:engineer|developer))|illustrator|animator|"
    r"user\s+research(?:er)?|market\s+research|analyst\s+relations|investigator|"
    r"credit\s+control|office|administrative|administrator\s+(?:assistant|office)|"
    r"facilit(?:y|ies)|real\s+estate|workplace\s+experience|legal\s+operations|"
    r"solutions?\s+consultant|value\s+engineer|sales\s+engineer|deployment\s+strategist|"
    r"enablement|data\s+protection|data\s+privacy|privacy\s+officer|data\s+entry|"
    r"master\s+data|business\s+analyst|financial\s+analyst|credit\s+analyst|risk\s+analyst|"
    r"pricing\s+analyst|game\s+(?:designer|producer|manager|artist)|producer|artist|"
    r"localization|translator|linguist|interpreter|publishing\s+manager|cs\s+manager|"
    r"contract\s+manager|purchaser|learning\s+(?:&|and)\s+development|\bl&d\b|"
    r"heat\s+pumps?|hydraulics?|building\s+technolog\w*|export\s+control|\bsox\b|"
    r"controls?\s+tester|\behs\b|\bhse\b|health\s+(?:&|and)\s+safety|warhead|munitions?|"
    r"audio[\s-]?visual|\bav\s+engineer|superconduct\w*|thin\s+film|cryogenic\w*|"
    r"training\s+engineer|proposal\s+engineer|project\s+engineer|public\s+policy)\b"
)

# Engineering disciplines outside software/data/AI (unless robotics/embedded/hardware).
_NON_SOFTWARE_ENGINEERING = _rx(
    r"\b(?:mechanical|civil|structural|chemical|process|manufacturing|production\s+line|"
    r"propulsion|thermal|aerospace|avionics|materials?|nuclear|plasma|optical|laser|hvac|"
    r"solar|photovoltaic|battery|energy|electrical|field|service|maintenance|"
    r"facilities|quality|validation|commissioning|installation|construction|cost|"
    r"industrial|packaging|tooling|piping|welding|rf|antenna|simulation\s+(?:test|lab)|"
    r"test\s+(?:bench|stand)|sales|presales|value)\b"
    # up to two short intervening words/brackets: "Electrical (Lab) Engineer"
    r"(?:[\s(),/&-]+[\w]+){0,2}?[\s(),/&-]+(?:engineer|engineering)s?\b"
)

_CATEGORY_RULES: list[tuple[RoleCategory, re.Pattern[str]]] = [
    (
        "AI / ML",
        _rx(
            r"\b(?:machine\s+learning|\bml\b|mlops|ml[\s-]?ops|deep\s+learning|\bllms?\b|\bnlp\b|"
            r"natural\s+language|computer\s+vision|\bgenai\b|generative|applied\s+scientist|"
            r"research\s+(?:scientist|engineer)|ai\s+research\w*|reinforcement\s+learning|"
            r"foundation\s+models?|post[\s-]?training|pre[\s-]?training|inference|"
            r"prompt\s+engineer|artificial\s+intelligence|speech\s+(?:recognition|synthesis)|"
            r"(?:applied\s+)?ai\b(?:[\s/-]+(?:\w+\s+){0,2})?" + _ROLE_NOUN + r"|"
            r"(?:head|director|vp|lead)\s+of\s+(?:ai|ml|machine\s+learning)\b|"
            r"\bai\s+(?:lead|specialist|platform|infrastructure|systems?|agents?)\b|"
            r"member\s+of\s+technical\s+staff\s*[-,–]\s*(?:post|pre|ml|ai|research|"
            r"inference|training|model))"
        ),
    ),
    (
        "Embedded / Robotics",
        _rx(
            r"\b(?:embedded|firmware|robotics?|robot|\bros2?\b|fpga|asic|hardware\s+"
            r"(?:engineer|developer|design)|electronics?\s+(?:engineer|design)|mechatronics?|"
            r"autonomy|autonomous\s+(?:systems?|driving|vehicles?)|slam|motion\s+planning|"
            r"control(?:s)?\s+(?:systems?\s+)?engineer|perception\s+engineer|drones?|uav|"
            r"pcb|silicon|chip\s+design|rtos|iot\s+engineer|edge\s+devices?)\b"
        ),
    ),
    (
        "Security",
        _rx(
            r"\b(?:security\s+" + _ROLE_NOUN + r"|(?:app|application|product|cloud|platform|"
            r"infrastructure|network|offensive|information)\s+security|appsec|infosec|"
            r"cyber\s?security|cyber|penetration\s+test\w*|pentest\w*|red\s+team|blue\s+team|"
            r"\bsoc\b\s+analyst|detection\s+(?:and\s+response\s+)?engineer|threat\s+"
            r"(?:intelligence|detection|hunter)|cryptograph\w*|security\s+(?:researcher|"
            r"operations|architect|lead|specialist)|\biam\s+engineer|devsecops|"
            r"head\s+of\s+security|\bciso\b)\b"
        ),
    ),
    (
        "DevOps / Cloud",
        _rx(
            r"\b(?:devops|site\s+reliability|\bsre\b|platform\s+" + _ROLE_NOUN + r"|"
            r"infrastructure\s+" + _ROLE_NOUN + r"|cloud\s+" + _ROLE_NOUN + r"|kubernetes|"
            r"\bk8s\b|production\s+engineer|release\s+engineer|build\s+engineer|"
            r"observability|network\s+engineer|systems?\s+(?:administrator|engineer)|sysadmin|"
            r"database\s+(?:administrator|reliability|engineer)|\bdba\b|it\s+infrastructure|"
            r"(?:it|systems?)\s+(?:operations|administrator|engineer)|linux\s+engineer|"
            r"developer\s+(?:experience|productivity|platform)|dev\s?ex|ci/cd|"
            r"head\s+of\s+(?:platform|infrastructure))\b"
        ),
    ),
    (
        "Mobile",
        _rx(
            r"\b(?:ios|android|mobile|react\s+native|flutter|swift(?:ui)?\s+"
            + _ROLE_NOUN
            + r"|kotlin\s+multiplatform)\b"
        ),
    ),
    (
        "Data",
        _rx(
            r"\b(?:data\s+(?:engineer|engineering|scientist|science|analyst|analytics|platform|"
            r"architect|warehouse|infrastructure|modell?er|developer|lead|specialist)|"
            r"data\s+\w+\s+(?:engineer|scientist|analyst)|"
            r"analytics\s+(?:engineer|lead|manager|developer)|\bbi\s+(?:"
            + _ROLE_NOUN
            + r"|developer)|business\s+intelligence|product\s+analyst|marketing\s+analyst|"
            r"(?:quantitative|quant)\s+(?:analyst|researcher|developer|engineer)|"
            r"decision\s+scien\w*|\betl\b|big\s+data|statistician|data\s+&\s+analytics|"
            r"head\s+of\s+(?:data|analytics)|analytics\s+&\s+insights|insights\s+analyst)\b"
        ),
    ),
    (
        "QA / Test",
        _rx(
            r"\b(?:\bqa\b|quality\s+assurance|sdet|test\s+automation|automation\s+tester|"
            r"software\s+(?:test|tester|quality)|tester|(?:software\s+)?test\s+engineer|"
            r"qa\s+automation|quality\s+engineer(?:ing)?\s+(?:software|automation)|"
            r"software\s+development\s+engineer\s+in\s+test|engineer\s+in\s+test)\b"
        ),
    ),
    (
        "Engineering Management",
        _rx(
            r"\b(?:engineering\s+(?:manager|director|lead|leader)|head\s+of\s+(?:engineering|"
            r"software|technology|tech|development)|(?:vp|vice\s+president)(?:,)?\s+(?:of\s+)?"
            r"engineering|director(?:,)?\s+(?:of\s+)?(?:software\s+)?engineering|\bcto\b|"
            r"chief\s+technology\s+officer|software\s+(?:development\s+)?manager|"
            r"development\s+manager|manager(?:,)?\s+(?:of\s+)?(?:software\s+)?engineering|"
            r"tech(?:nical)?\s+lead\s+manager|\btlm\b)\b"
        ),
    ),
    ("Full-Stack", _rx(r"\bfull[\s-]?stack\b")),
    (
        "Frontend",
        _rx(
            r"\b(?:front[\s-]?end|\breact\b(?!\s+native)|angular|vue(?:\.js)?|"
            r"\bui\s+(?:engineer|developer)|ux\s+engineer|web\s+developer|design\s+engineer|"
            r"design\s+technologist|(?:javascript|typescript)\s+(?:engineer|developer)|"
            r"web\s+engineer|creative\s+(?:developer|technologist))\b"
        ),
    ),
    (
        "Backend",
        _rx(
            r"\b(?:back[\s-]?end|server[\s-]side|api\s+(?:engineer|developer)|"
            r"(?:java|golang|go|python|ruby|rails|php|scala|elixir|\.net|c#|c\+\+|rust|kotlin|"
            r"node(?:\.?js)?|django|spring)\s+(?:" + _ROLE_NOUN + r")|"
            r"distributed\s+systems)\b"
        ),
    ),
    (
        # Specific non-generalist tech roles, checked before the generalist
        # "Software Engineering" bucket so "Forward Deployed Engineer" is not swallowed.
        "Other Tech",
        _rx(
            r"\b(?:solutions?\s+(?:engineer|architect)|"
            r"forward[\s-]deployed\s+(?:engineer|software)|developer\s+(?:advocate|relations)|"
            r"devrel|technical\s+writer|technical\s+program(?:me)?\s+manager|"
            r"(?:software|solution|enterprise|technical|cloud|systems?)\s+architect|"
            r"applications?\s+engineer|deployment\s+engineer|integration\s+engineer|"
            r"implementation\s+engineer|it\s+(?:specialist|engineer|administrator|operations|"
            r"manager|platforms?\s+engineer)|"
            r"quantum\s+(?:software\s+)?(?:engineer|scientist|researcher)|"
            r"gtm\s+(?:systems\s+)?engineer|erp\s+engineer|grc\s+engineer|workplace\s+engineer|"
            r"identity\s+engineer|computational\s+engineer|"
            r"(?:testing|verification|automation|r&d|simulation)\s+engineer)\b"
        ),
    ),
    (
        "Software Engineering",
        _rx(
            r"\b(?:software\s+(?:" + _ROLE_NOUN + r"|development|engineering)|programmer|"
            r"member\s+of\s+technical\s+staff|product\s+engineer|founding\s+engineer|"
            r"research\s+software\s+engineer|game\s+(?:developer|programmer|engineer)|"
            r"gameplay|graphics\s+(?:engineer|programmer)|engine\s+programmer|"
            r"applications?\s+developer|(?:junior|senior|staff|principal|lead|associate)\s+"
            r"(?:engineer|developer)s?|(?:^|[\s(,-])(?:engineer|developer)s?(?:$|[\s),-]))"
        ),
    ),
]

_STUDENT = _rx(
    r"\b(?:intern|interns|internship|working\s+student|werkstudent(?:in)?|student|"
    r"thesis|abschlussarbeit|trainee|apprentice(?:ship)?|co[\s-]?op|graduate\s+program(?:me)?)\b"
)
# Descriptive student titles ("Internship in Development of an AI-Based ...",
# "Working Student in Machine Learning / Software Development") rarely carry a role noun,
# so for student titles the *topic* decides the category.
_STUDENT_TOPICS: list[tuple[RoleCategory, re.Pattern[str]]] = [
    (
        "AI / ML",
        _rx(
            r"\b(?:ai|a\.i\.|ai[\s-]based|ai[\s-]powered|artificial\s+intelligence|"
            r"machine\s+learning|ml|deep\s+learning|llms?|nlp|computer\s+vision|genai|"
            r"generative|neural\s+networks?|reinforcement\s+learning)\b"
        ),
    ),
    ("Embedded / Robotics", _rx(r"\b(?:robotics?|embedded|firmware|fpga|autonomous)\b")),
    ("Security", _rx(r"\b(?:cyber\s?security|it\s+security|information\s+security|security)\b")),
    (
        "Data",
        _rx(
            r"\b(?:data\s+(?:science|analytics|analysis|engineering|platform|management)|"
            r"analytics|business\s+intelligence|bi|statistics|data)\b"
        ),
    ),
    ("DevOps / Cloud", _rx(r"\b(?:devops|cloud|infrastructure|kubernetes|sre)\b")),
    ("Mobile", _rx(r"\b(?:ios|android|mobile\s+(?:app|development))\b")),
    (
        "Software Engineering",
        _rx(
            r"\b(?:software(?:\s+(?:development|engineering))?|programming|coding|"
            r"web\s+development|app\s+development|backend|frontend|full[\s-]?stack|"
            r"it\s+development|computer\s+science|informatics)\b"
        ),
    ),
]


def classify_role(title: str) -> RoleCategory | None:
    """Return the RoleCategory for a tech/AI/data title, or ``None`` for non-tech roles."""
    text = strip_gender_suffixes(title)
    if _NON_TECH.search(text) and not _STRONG_TECH.search(text):
        return None
    if _NON_SOFTWARE_ENGINEERING.search(text) and not _CATEGORY_RULES[1][1].search(text):
        # Mechanical/electrical/field/... engineering, unless embedded/robotics/hardware.
        if not _STRONG_TECH.search(text):
            return None
    for category, pattern in _CATEGORY_RULES:
        if pattern.search(text):
            return category
    if _STUDENT.search(text):
        for category, pattern in _STUDENT_TOPICS:
            if pattern.search(text):
                return category
    return None


def explain_role_rejection(title: str) -> str:
    """Human-readable reason why :func:`classify_role` returned ``None``."""
    text = strip_gender_suffixes(title)
    match = _NON_TECH.search(text)
    if match and not _STRONG_TECH.search(text):
        return f"non-tech function '{match.group(0)}'"
    match = _NON_SOFTWARE_ENGINEERING.search(text)
    if match:
        return f"non-software engineering '{match.group(0)}'"
    return "no tech/AI/data role signal in title"
