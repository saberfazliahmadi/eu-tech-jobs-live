"""Deterministic European location normalization and workplace-type inference.

Raw ATS location strings are split into segments, each segment is classified as one or
more supported European countries, explicitly non-European, or unknown. A strict
non-Europe guard runs on every segment, so ``Paris, TX`` / ``London, ON`` /
``Dublin, OH`` never leak into the European feed.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final, cast

from job_tracker.models import SupportedCountry, WorkplaceType

REMOTE_EUROPE: Final = "Remote (Europe)"
REMOTE_GLOBAL: Final = "Remote (Global)"
_REMOTE_LABELS = {REMOTE_EUROPE, REMOTE_GLOBAL}

# --- Text cleaning -------------------------------------------------------------------------

_EMOJI = re.compile(
    "["
    "\U0001f1e6-\U0001f1ff"  # regional indicators (flags)
    "\U0001f300-\U0001faff"  # pictographs, emoticons, symbols
    "☀-➿"  # misc symbols, dingbats
    "️‍​‌⁠"  # variation selector, zero-width chars
    "]+"
)
_DECORATIVE = re.compile(r"[•·●▪►★☆|]+")
_SEGMENT_SPLIT = re.compile(r"\s*(?:;|\||\s/\s|\n)\s*")


def fold(text: str) -> str:
    """Casefold and strip accents (``München`` -> ``munchen``, ``Kraków`` -> ``krakow``)."""
    text = text.replace("ß", "ss").replace("ł", "l").replace("Ł", "L").replace("ø", "o")
    text = text.replace("Ø", "O").replace("æ", "ae").replace("Æ", "AE")
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def clean_location_text(text: str) -> str:
    """Remove flag emoji / decorative symbols and collapse whitespace."""
    text = _EMOJI.sub(" ", text)
    text = _DECORATIVE.sub(";", text)
    return " ".join(text.split())


def _balance_brackets(text: str) -> str:
    """Drop only *unbalanced* edge brackets: "(Remote" -> "Remote", "Berlin (DE)" kept."""
    while text.startswith("(") and text.count("(") > text.count(")"):
        text = text[1:].strip()
    while text.endswith(")") and text.count(")") > text.count("("):
        text = text[:-1].strip()
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    return text


def split_segments(texts: Iterable[str | None]) -> list[str]:
    """Split raw location strings into individual, cleaned, de-duplicated segments."""
    segments: list[str] = []
    seen: set[str] = set()
    for raw in texts:
        if not raw:
            continue
        for part in _SEGMENT_SPLIT.split(clean_location_text(raw)):
            part = _balance_brackets(part.strip(" ,-–—"))
            key = fold(part)
            if part and key not in seen:
                seen.add(key)
                segments.append(part)
    return segments


# --- Gazetteer -----------------------------------------------------------------------------

COUNTRY_NAMES: dict[str, SupportedCountry] = {
    "germany": "Germany", "deutschland": "Germany", "allemagne": "Germany", "alemania": "Germany",
    "netherlands": "Netherlands", "the netherlands": "Netherlands", "nederland": "Netherlands",
    "pays-bas": "Netherlands",
    "united kingdom": "United Kingdom", "great britain": "United Kingdom",
    "uk": "United Kingdom", "u.k.": "United Kingdom", "britain": "United Kingdom",
    "northern ireland": "United Kingdom",  # must out-rank "ireland" (longest match wins)
    "switzerland": "Switzerland", "schweiz": "Switzerland", "suisse": "Switzerland",
    "svizzera": "Switzerland",
    "austria": "Austria", "osterreich": "Austria", "autriche": "Austria",
    "france": "France", "frankreich": "France", "francia": "France",
    "ireland": "Ireland", "eire": "Ireland", "republic of ireland": "Ireland",
    "sweden": "Sweden", "sverige": "Sweden", "suede": "Sweden",
    "denmark": "Denmark", "danmark": "Denmark",
    "norway": "Norway", "norge": "Norway",
    "finland": "Finland", "suomi": "Finland",
    "iceland": "Iceland",
    "spain": "Spain", "espana": "Spain", "espagne": "Spain", "spanien": "Spain",
    "portugal": "Portugal",
    "italy": "Italy", "italia": "Italy", "italie": "Italy", "italien": "Italy",
    "belgium": "Belgium", "belgique": "Belgium", "belgie": "Belgium", "belgien": "Belgium",
    "luxembourg": "Luxembourg", "luxemburg": "Luxembourg",
    "poland": "Poland", "polska": "Poland", "polen": "Poland", "pologne": "Poland",
    "czechia": "Czechia", "czech republic": "Czechia", "cesko": "Czechia",
    "estonia": "Estonia", "eesti": "Estonia",
    "lithuania": "Lithuania", "lietuva": "Lithuania",
    "latvia": "Latvia", "latvija": "Latvia",
    "hungary": "Hungary", "magyarorszag": "Hungary",
    "romania": "Romania",
    "croatia": "Croatia", "hrvatska": "Croatia",
    "slovakia": "Slovakia", "slovensko": "Slovakia",
    "slovenia": "Slovenia", "slovenija": "Slovenia",
    "greece": "Greece", "hellas": "Greece",
    "bulgaria": "Bulgaria",
}  # fmt: skip

# Sub-national regions (lower priority than explicit country names).
REGIONS: dict[str, SupportedCountry] = {
    "england": "United Kingdom", "scotland": "United Kingdom", "wales": "United Kingdom",
    "greater london": "United Kingdom", "holland": "Netherlands",
    "bavaria": "Germany", "bayern": "Germany", "hesse": "Germany", "hessen": "Germany",
    "north rhine-westphalia": "Germany", "nordrhein-westfalen": "Germany", "nrw": "Germany",
    "baden-wurttemberg": "Germany", "saxony": "Germany", "sachsen": "Germany",
    "lower saxony": "Germany", "niedersachsen": "Germany", "brandenburg": "Germany",
    "schleswig-holstein": "Germany", "thuringia": "Germany", "rhineland-palatinate": "Germany",
    "ile-de-france": "France", "idf": "France", "auvergne-rhone-alpes": "France",
    "provence": "France", "occitanie": "France", "nouvelle-aquitaine": "France",
    "catalonia": "Spain", "cataluna": "Spain", "catalunya": "Spain",
    "comunidad de madrid": "Spain", "andalusia": "Spain", "basque country": "Spain",
    "lombardy": "Italy", "lombardia": "Italy", "lazio": "Italy", "piedmont": "Italy",
    "piemonte": "Italy", "emilia-romagna": "Italy", "campania": "Italy", "veneto": "Italy",
    "uusimaa": "Finland", "pirkanmaa": "Finland",
    "skane": "Sweden", "norrbotten": "Sweden", "vastra gotaland": "Sweden",
    "nordland": "Norway", "viken": "Norway",
    "hovedstaden": "Denmark", "capital region of denmark": "Denmark",
    "greater poland": "Poland", "masovia": "Poland", "mazowieckie": "Poland",
    "masovian voivodeship": "Poland", "lesser poland": "Poland", "malopolskie": "Poland",
    "lower silesia": "Poland", "dolnoslaskie": "Poland", "pomerania": "Poland",
    "noord-holland": "Netherlands", "north holland": "Netherlands",
    "zuid-holland": "Netherlands", "south holland": "Netherlands",
    "noord-brabant": "Netherlands", "north brabant": "Netherlands",
    "flanders": "Belgium", "wallonia": "Belgium", "vlaanderen": "Belgium",
    "tyrol": "Austria", "tirol": "Austria", "styria": "Austria", "vorarlberg": "Austria",
    "attica": "Greece", "dalmatia": "Croatia",
}  # fmt: skip

CITIES: dict[str, SupportedCountry] = {
    # Germany
    "berlin": "Germany", "munich": "Germany", "munchen": "Germany", "muenchen": "Germany",
    "hamburg": "Germany", "frankfurt": "Germany", "cologne": "Germany", "koln": "Germany",
    "koeln": "Germany", "dusseldorf": "Germany", "duesseldorf": "Germany",
    "stuttgart": "Germany", "leipzig": "Germany", "dresden": "Germany", "nuremberg": "Germany",
    "nurnberg": "Germany", "nuernberg": "Germany", "karlsruhe": "Germany",
    "heidelberg": "Germany", "freiburg": "Germany", "hannover": "Germany", "hanover": "Germany",
    "bremen": "Germany", "bonn": "Germany", "essen": "Germany", "dortmund": "Germany",
    "mannheim": "Germany", "aachen": "Germany", "potsdam": "Germany", "augsburg": "Germany",
    "regensburg": "Germany", "garching": "Germany", "parsdorf": "Germany", "ulm": "Germany",
    "jena": "Germany", "chemnitz": "Germany", "rostock": "Germany", "kiel": "Germany",
    "munster": "Germany", "wiesbaden": "Germany", "mainz": "Germany", "darmstadt": "Germany",
    "erlangen": "Germany", "ingolstadt": "Germany", "wolfsburg": "Germany",
    "leonberg": "Germany", "lohne": "Germany", "bochum": "Germany", "duisburg": "Germany",
    "magdeburg": "Germany", "saarbrucken": "Germany", "oberkochen": "Germany",
    "unterfohring": "Germany", "pullach": "Germany", "ketzin": "Germany",
    "bischofsheim": "Germany", "riederich": "Germany", "paderborn": "Germany",
    "gutersloh": "Germany", "bielefeld": "Germany", "osnabruck": "Germany",
    "braunschweig": "Germany", "gottingen": "Germany", "wurzburg": "Germany",
    "euskirchen": "Germany", "bremerhaven": "Germany", "deggendorf": "Germany",
    "remscheid": "Germany", "kassel": "Germany", "rosenheim": "Germany", "hildesheim": "Germany",
    "moers": "Germany", "oldenburg": "Germany", "neubrandenburg": "Germany",
    "luneburg": "Germany", "seevetal": "Germany", "kempten": "Germany", "weimar": "Germany",
    "wuppertal": "Germany", "solingen": "Germany", "leverkusen": "Germany", "hagen": "Germany",
    "neumunster": "Germany", "gerlingen": "Germany", "renningen": "Germany",
    "reutlingen": "Germany", "ludwigsburg": "Germany", "heilbronn": "Germany",
    "deutschlandweit": "Germany", "bundesweit": "Germany",
    # Netherlands
    "amsterdam": "Netherlands", "rotterdam": "Netherlands", "the hague": "Netherlands",
    "den haag": "Netherlands", "utrecht": "Netherlands", "eindhoven": "Netherlands",
    "delft": "Netherlands", "groningen": "Netherlands", "leiden": "Netherlands",
    "haarlem": "Netherlands", "amersfoort": "Netherlands", "hilversum": "Netherlands",
    "nijmegen": "Netherlands", "arnhem": "Netherlands", "enschede": "Netherlands",
    "zwolle": "Netherlands", "breda": "Netherlands", "tilburg": "Netherlands",
    "maastricht": "Netherlands", "hoofddorp": "Netherlands", "amstelveen": "Netherlands",
    # United Kingdom
    "london": "United Kingdom", "manchester": "United Kingdom", "edinburgh": "United Kingdom",
    "glasgow": "United Kingdom", "cambridge": "United Kingdom", "oxford": "United Kingdom",
    "bristol": "United Kingdom", "leeds": "United Kingdom", "birmingham": "United Kingdom",
    "belfast": "United Kingdom", "cardiff": "United Kingdom", "brighton": "United Kingdom",
    "newcastle": "United Kingdom", "reading": "United Kingdom", "sheffield": "United Kingdom",
    "liverpool": "United Kingdom", "nottingham": "United Kingdom",
    "hatfield": "United Kingdom", "chatham": "United Kingdom", "crawley": "United Kingdom",
    "southampton": "United Kingdom", "milton keynes": "United Kingdom",
    "guildford": "United Kingdom", "bath": "United Kingdom", "york": "United Kingdom",
    "leicester": "United Kingdom", "coventry": "United Kingdom", "aberdeen": "United Kingdom",
    "dundee": "United Kingdom", "swansea": "United Kingdom", "exeter": "United Kingdom",
    "plymouth": "United Kingdom", "norwich": "United Kingdom", "rotherham": "United Kingdom",
    "wirral": "United Kingdom", "south tyneside": "United Kingdom",
    # Switzerland
    "zurich": "Switzerland", "zuerich": "Switzerland", "geneva": "Switzerland",
    "geneve": "Switzerland", "genf": "Switzerland", "lausanne": "Switzerland",
    "basel": "Switzerland", "bern": "Switzerland", "berne": "Switzerland", "zug": "Switzerland",
    "lugano": "Switzerland", "st. gallen": "Switzerland", "st gallen": "Switzerland",
    "sankt gallen": "Switzerland", "winterthur": "Switzerland", "lucerne": "Switzerland",
    "luzern": "Switzerland", "baar": "Switzerland", "schlieren": "Switzerland",
    # Austria
    "vienna": "Austria", "wien": "Austria", "graz": "Austria", "linz": "Austria",
    "salzburg": "Austria", "innsbruck": "Austria", "klagenfurt": "Austria",
    # France
    "paris": "France", "lyon": "France", "marseille": "France", "toulouse": "France",
    "bordeaux": "France", "nantes": "France", "lille": "France", "montpellier": "France",
    "nice": "France", "rennes": "France", "strasbourg": "France", "grenoble": "France",
    "sophia antipolis": "France", "aubervilliers": "France", "saint-denis": "France",
    "la defense": "France", "boulogne-billancourt": "France",
    "issy-les-moulineaux": "France", "levallois-perret": "France", "neuilly-sur-seine": "France",
    "aix-en-provence": "France", "clermont-ferrand": "France", "massy": "France",
    "palaiseau": "France", "saclay": "France", "annecy": "France", "niort": "France",
    "brest": "France", "saint-nazaire": "France", "mulhouse": "France", "metz": "France",
    "colmar": "France", "nancy": "France", "besancon": "France", "caen": "France",
    "rouen": "France", "reims": "France", "dijon": "France", "tours": "France",
    "angers": "France", "le mans": "France", "orleans": "France", "limoges": "France",
    "poitiers": "France", "perpignan": "France", "toulon": "France", "avignon": "France",
    "saint-ouen": "France", "venissieux": "France", "chatillon": "France", "montreuil": "France",
    # Ireland
    "dublin": "Ireland", "cork": "Ireland", "galway": "Ireland", "limerick": "Ireland",
    # Nordics
    "stockholm": "Sweden", "gothenburg": "Sweden", "goteborg": "Sweden", "malmo": "Sweden",
    "uppsala": "Sweden", "lund": "Sweden", "kiruna": "Sweden", "linkoping": "Sweden",
    "copenhagen": "Denmark", "kobenhavn": "Denmark", "aarhus": "Denmark", "odense": "Denmark",
    "aalborg": "Denmark",
    "oslo": "Norway", "bergen": "Norway", "trondheim": "Norway", "stavanger": "Norway",
    "andenes": "Norway",
    "helsinki": "Finland", "espoo": "Finland", "tampere": "Finland", "oulu": "Finland",
    "turku": "Finland", "vantaa": "Finland",
    "reykjavik": "Iceland",
    # Southern Europe
    "madrid": "Spain", "barcelona": "Spain", "barcelone": "Spain", "valencia": "Spain",
    "seville": "Spain", "sevilla": "Spain", "malaga": "Spain", "bilbao": "Spain",
    "zaragoza": "Spain", "palma": "Spain", "las palmas": "Spain", "alicante": "Spain",
    "granada": "Spain", "san sebastian": "Spain", "a coruna": "Spain", "vigo": "Spain",
    "lisbon": "Portugal", "lisboa": "Portugal", "porto": "Portugal", "braga": "Portugal",
    "coimbra": "Portugal", "aveiro": "Portugal", "funchal": "Portugal",
    "milan": "Italy", "milano": "Italy", "rome": "Italy", "roma": "Italy", "turin": "Italy",
    "torino": "Italy", "naples": "Italy", "napoli": "Italy", "bologna": "Italy",
    "florence": "Italy", "firenze": "Italy", "genoa": "Italy", "genova": "Italy",
    "pisa": "Italy", "trento": "Italy", "padova": "Italy", "padua": "Italy",
    "verona": "Italy", "bari": "Italy", "venice": "Italy", "venezia": "Italy",
    "teodora": "Italy",
    "athens": "Greece", "athina": "Greece", "thessaloniki": "Greece", "heraklion": "Greece",
    "patras": "Greece",
    # Benelux
    "brussels": "Belgium", "bruxelles": "Belgium", "brussel": "Belgium", "antwerp": "Belgium",
    "antwerpen": "Belgium", "ghent": "Belgium", "gent": "Belgium", "leuven": "Belgium",
    "liege": "Belgium", "louvain": "Belgium", "mechelen": "Belgium",
    "luxembourg city": "Luxembourg", "esch-sur-alzette": "Luxembourg",
    # Central & Eastern Europe
    "warsaw": "Poland", "warszawa": "Poland", "krakow": "Poland", "cracow": "Poland",
    "wroclaw": "Poland", "gdansk": "Poland", "poznan": "Poland", "lodz": "Poland",
    "katowice": "Poland", "gdynia": "Poland", "szczecin": "Poland", "lublin": "Poland",
    "robakowo": "Poland", "bialystok": "Poland",
    "prague": "Czechia", "praha": "Czechia", "brno": "Czechia", "ostrava": "Czechia",
    "pilsen": "Czechia", "plzen": "Czechia", "chrastany": "Czechia",
    "tallinn": "Estonia", "tartu": "Estonia",
    "vilnius": "Lithuania", "kaunas": "Lithuania",
    "riga": "Latvia",
    "budapest": "Hungary", "debrecen": "Hungary", "szeged": "Hungary",
    "bucharest": "Romania", "bucuresti": "Romania", "cluj": "Romania",
    "cluj-napoca": "Romania", "iasi": "Romania", "timisoara": "Romania", "brasov": "Romania",
    "zagreb": "Croatia", "split": "Croatia", "rijeka": "Croatia", "osijek": "Croatia",
    "bratislava": "Slovakia", "kosice": "Slovakia",
    "ljubljana": "Slovenia", "maribor": "Slovenia",
    "sofia": "Bulgaria", "plovdiv": "Bulgaria", "varna": "Bulgaria",
}  # fmt: skip

ISO_CODES: dict[str, SupportedCountry] = {
    "DE": "Germany", "NL": "Netherlands", "UK": "United Kingdom", "GB": "United Kingdom",
    "CH": "Switzerland", "AT": "Austria", "FR": "France", "IE": "Ireland", "SE": "Sweden",
    "DK": "Denmark", "NO": "Norway", "FI": "Finland", "IS": "Iceland", "ES": "Spain",
    "PT": "Portugal", "IT": "Italy", "BE": "Belgium", "LU": "Luxembourg", "PL": "Poland",
    "CZ": "Czechia", "EE": "Estonia", "LT": "Lithuania", "LV": "Latvia", "HU": "Hungary",
    "RO": "Romania", "HR": "Croatia", "SK": "Slovakia", "SI": "Slovenia", "GR": "Greece",
    "BG": "Bulgaria",
}  # fmt: skip

# EU ISO codes that are also US-state / Canadian-province codes (Delaware, Newfoundland,
# Saskatchewan). Only trusted when a European city/region appears in the same segment.
_AMBIGUOUS_ISO = {"DE", "NL", "SK"}

US_STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA",
    "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT",
    "VA", "WA", "WV", "WI", "WY", "DC",
}  # fmt: skip
CA_PROVINCE_CODES = {"ON", "QC", "BC", "AB", "MB", "NS", "NB", "NL", "PE", "SK", "YT", "NT", "NU"}

NON_EUROPE_NAMES = [
    # US states & Canadian provinces
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut",
    "delaware", "florida", "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa",
    "kansas", "kentucky", "louisiana", "maine", "maryland", "massachusetts", "michigan",
    "minnesota", "mississippi", "missouri", "montana", "nebraska", "nevada", "new hampshire",
    "new jersey", "new mexico", "new york", "north carolina", "north dakota", "ohio",
    "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina", "south dakota",
    "tennessee", "texas", "utah", "vermont", "virginia", "washington", "west virginia",
    "wisconsin", "wyoming", "district of columbia", "new england",
    "ontario", "quebec", "british columbia", "alberta", "manitoba", "nova scotia",
    "new brunswick", "newfoundland", "saskatchewan",
    # Countries & macro-regions outside the supported set
    "united states", "usa", "u.s.", "u.s.a.", "america", "americas", "north america",
    "south america", "latin america", "latam", "namer", "amer", "noram", "apac", "apj",
    "asia", "asia pacific", "middle east", "mena", "africa", "oceania",
    "canada", "mexico", "brazil", "brasil", "argentina", "chile", "colombia", "peru",
    "uruguay", "costa rica", "india", "china", "japan", "korea", "south korea", "singapore",
    "hong kong", "taiwan", "australia", "new zealand", "indonesia", "malaysia",
    "philippines", "vietnam", "thailand", "israel", "turkey", "turkiye",
    "united arab emirates", "uae", "saudi arabia", "ksa", "qatar", "egypt", "nigeria",
    "kenya", "south africa", "morocco", "tunisia", "pakistan", "bangladesh", "sri lanka",
    "ukraine", "serbia", "albania", "bosnia", "north macedonia", "macedonia", "montenegro",
    "kosovo", "moldova", "belarus", "russia", "armenia", "azerbaijan", "kazakhstan",
    "cyprus", "malta",
    # Large non-European cities that appear in ATS feeds
    "nyc", "san francisco", "seattle", "boston", "austin", "chicago", "denver",
    "los angeles", "san diego", "san jose", "palo alto", "mountain view", "sunnyvale",
    "menlo park", "atlanta", "miami", "dallas", "houston", "phoenix", "raleigh",
    "philadelphia", "pittsburgh", "minneapolis", "salt lake city", "portland",
    "framingham", "toronto", "vancouver", "montreal", "ottawa", "waterloo", "calgary",
    "bangalore", "bengaluru", "hyderabad", "pune", "mumbai", "delhi", "new delhi", "noida",
    "gurgaon", "gurugram", "chennai", "ahmedabad", "coimbatore", "kolkata", "karachi",
    "lahore", "dhaka", "colombo", "tokyo", "osaka", "shanghai", "beijing", "shenzhen",
    "guangzhou", "seoul", "taipei", "sydney", "melbourne", "brisbane", "auckland",
    "sao paulo", "rio de janeiro", "curitiba", "bogota", "medellin", "lima", "santiago",
    "buenos aires", "mexico city", "ciudad de mexico", "guadalajara", "monterrey",
    "tel aviv", "istanbul", "ankara", "cairo", "lagos", "nairobi", "cape town",
    "johannesburg", "tunis", "casablanca", "kyiv", "kiev", "lviv", "kharkiv", "belgrade",
    "novi sad", "tirana", "minsk", "moscow", "manila", "jakarta", "bangkok",
    "kuala lumpur", "ho chi minh", "hanoi", "dubai", "abu dhabi", "riyadh", "doha",
    "nicosia", "limassol", "paphos", "valletta", "yerevan", "tbilisi", "bellevue",
    "bay area", "silicon valley", "redmond", "dominican republic", "ivory coast",
    "cote d'ivoire", "cote divoire", "bolivia", "jordan", "kuwait", "bahrain", "oman",
    "senegal", "el salvador", "guatemala", "cambodia", "uganda", "panama", "honduras",
    "laos", "lao", "ecuador", "kyrgyzstan", "nicaragua", "myanmar", "venezuela", "paraguay",
    "ghana", "ethiopia", "rwanda", "tanzania", "zambia", "algeria", "lebanon", "iraq",
    "iran", "nepal", "mongolia", "puerto rico", "jamaica", "trinidad",
]  # fmt: skip

_REMOTE_EUROPE_TERMS = [
    "emea", "europe", "european union", "european", "eu", "eea", "cet", "cest", "dach",
    "nordics", "benelux", "baltics", "cee",
]  # fmt: skip
_REMOTE_GLOBAL_TERMS = ["worldwide", "world wide", "global", "anywhere", "international"]
_HQ_TERMS = ["hq", "headquarters", "headquarter", "head office"]
_REMOTE_TERMS = [
    "remote", "home based", "home-based", "homebased", "work from home", "wfh",
    "telecommute", "distributed", "fully remote", "100% remote",
]  # fmt: skip
_HYBRID_TERMS = ["hybrid"]
_ONSITE_TERMS = ["on-site", "onsite", "on site", "in-office", "in office", "office-based"]


def _alternation(terms: Iterable[str]) -> re.Pattern[str]:
    ordered = sorted({fold(t) for t in terms}, key=len, reverse=True)
    body = "|".join(re.escape(t) for t in ordered)
    return re.compile(rf"(?<![\w]){'(?:' + body + ')'}(?![\w])")


_COUNTRY_RE = _alternation(COUNTRY_NAMES)
_REGION_RE = _alternation(REGIONS)
_CITY_RE = _alternation(CITIES)
_NON_EUROPE_RE = _alternation(NON_EUROPE_NAMES)
_REMOTE_EUROPE_RE = _alternation(_REMOTE_EUROPE_TERMS)
_REMOTE_GLOBAL_RE = _alternation(_REMOTE_GLOBAL_TERMS)
_HQ_RE = _alternation(_HQ_TERMS)
_REMOTE_RE = _alternation(_REMOTE_TERMS)
_HYBRID_RE = _alternation(_HYBRID_TERMS)
_ONSITE_RE = _alternation(_ONSITE_TERMS)
_FOLDED_LOOKUP = {
    **{fold(k): v for k, v in REGIONS.items()},
    **{fold(k): v for k, v in CITIES.items()},
}
_FOLDED_COUNTRIES = {fold(k): v for k, v in COUNTRY_NAMES.items()}

# Upper-case 2-letter tokens (state/province/ISO codes) delimited by punctuation or spaces.
_CODE_TOKEN = re.compile(r"(?<![A-Za-z])([A-Z]{2})(?![A-Za-z])")
# Case-sensitive "US" (lower-case "us" is an ordinary English word).
_US_TOKEN = re.compile(r"(?<![A-Za-z])US(?![A-Za-z])")


# --- Segment classification ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SegmentResult:
    countries: tuple[str, ...]  # supported countries (incl. remote labels) found
    non_europe: bool  # an explicit non-European signal is present


def _ordered_unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def classify_segment(segment: str, hq_country: str | None = None) -> SegmentResult:
    """Classify one location segment.

    Priority: explicit country names / ISO codes > (cities, regions unless a non-European
    signal is present) > Remote (Europe) region > non-Europe > Remote (Global) > HQ.
    """
    folded = fold(segment)

    explicit = [_FOLDED_COUNTRIES[m.group(0)] for m in _COUNTRY_RE.finditer(folded)]
    local = [_FOLDED_LOOKUP[m.group(0)] for m in _REGION_RE.finditer(folded)]
    local += [_FOLDED_LOOKUP[m.group(0)] for m in _CITY_RE.finditer(folded)]

    codes = _CODE_TOKEN.findall(segment)
    non_europe = bool(_NON_EUROPE_RE.search(folded) or _US_TOKEN.search(segment))
    for code in codes:
        if code in _AMBIGUOUS_ISO:
            if local or segment.strip() == code:
                explicit.append(ISO_CODES[code])
            else:
                non_europe = True
        elif code in ISO_CODES:
            explicit.append(ISO_CODES[code])
        elif code in US_STATE_CODES or code in CA_PROVINCE_CODES:
            non_europe = True

    countries: list[str] = list(explicit)
    if not non_europe:
        # City / region names are only trusted without a conflicting non-EU signal
        # ("Paris, TX", "London, ON", "Dublin, OH", "Berlin, WI").
        countries += local
    if not countries and _REMOTE_EUROPE_RE.search(folded):
        countries.append(REMOTE_EUROPE)
    if not countries and not non_europe:
        if _REMOTE_GLOBAL_RE.search(folded):
            countries.append(REMOTE_GLOBAL)
        elif hq_country and _HQ_RE.search(folded):
            countries.append(hq_country)
    return SegmentResult(tuple(_ordered_unique(countries)), non_europe)


# --- Workplace inference -------------------------------------------------------------------


def normalize_workplace_hint(hint: str | None) -> WorkplaceType:
    """Map raw ATS hints (``OnSite``, ``onsite``, ``On site, Remote``...) onto WorkplaceType."""
    if not hint:
        return "Unknown"
    folded = fold(hint)
    if _HYBRID_RE.search(folded):
        return "Hybrid"
    if _REMOTE_RE.search(folded):
        return "Remote"
    if _ONSITE_RE.search(folded) or folded in {"office", "in person", "in-person"}:
        return "On-site"
    return "Unknown"


def _text_workplace(texts: Iterable[str]) -> WorkplaceType:
    folded = " | ".join(fold(t) for t in texts if t)
    if _HYBRID_RE.search(folded):
        return "Hybrid"
    if _REMOTE_RE.search(folded) or _REMOTE_GLOBAL_RE.search(folded):
        return "Remote"
    if _ONSITE_RE.search(folded):
        return "On-site"
    return "Unknown"


def infer_workplace(
    hint: str | None, location_texts: Iterable[str], title: str, countries: Iterable[str]
) -> WorkplaceType:
    """Combine the ATS hint with location/title signals.

    An explicit ATS hint wins; otherwise location strings, then the title. A posting whose
    only countries are remote labels is Remote.
    """
    workplace = normalize_workplace_hint(hint)
    if workplace == "Unknown":
        workplace = _text_workplace(location_texts)
    if workplace == "Unknown":
        workplace = _text_workplace([title])
    if workplace == "Unknown":
        country_list = list(countries)
        if country_list and all(c in _REMOTE_LABELS for c in country_list):
            workplace = "Remote"
    return workplace


# --- Public API ----------------------------------------------------------------------------


def _is_remote_only(segment: str) -> bool:
    """A bare remote marker with no geography, e.g. ``Remote`` or ``Home based``."""
    stripped = _REMOTE_RE.sub(" ", fold(segment))
    return bool(_REMOTE_RE.search(fold(segment))) and not re.search(r"\w", stripped)


def resolve_countries(
    texts: Iterable[str | None], hq_country: str | None = None
) -> tuple[list[str], bool]:
    """Resolve all supported countries from raw location strings.

    Returns ``(countries, saw_remote_only)``; ``countries`` keeps first-seen order.
    """
    countries: list[str] = []
    remote_only = False
    for segment in split_segments(texts):
        result = classify_segment(segment, hq_country)
        countries.extend(result.countries)
        if not result.countries and not result.non_europe and _is_remote_only(segment):
            remote_only = True
    return _ordered_unique(countries), remote_only


def normalize_location(
    location_raw: str | None,
    additional_locations: Iterable[str] = (),
    *,
    hq_country: str | None = None,
    workplace_hint: str | None = None,
    title: str = "",
) -> tuple[SupportedCountry, list[SupportedCountry], WorkplaceType] | None:
    """Return ``(primary_country, additional_countries, workplace_type)`` or None.

    ``None`` means no supported European (or Europe-eligible remote) location was found,
    so the job must be dropped.

    A bare ``Remote`` with no geography resolves to the company's remote HQ label when the
    company is remote-first, otherwise to ``Remote (Europe)`` (European employer).
    """
    texts = [location_raw, *additional_locations]
    countries, remote_only = resolve_countries(texts, hq_country)
    if not countries and remote_only and hq_country:
        countries = [hq_country if hq_country in _REMOTE_LABELS else REMOTE_EUROPE]
    if not countries:
        return None
    workplace = infer_workplace(workplace_hint, [t for t in texts if t], title, countries)
    primary, *rest = cast(list[SupportedCountry], countries)
    return primary, rest, workplace


# --- Display location ----------------------------------------------------------------------

_PLACEHOLDER = re.compile(
    r"(?:n/?a|tbd|tba|tbc|location|locations|unknown|none|null|nil|undefined|various|"
    r"multiple(?:\s+locations)?|see\s+(?:description|below)|-+|\.+|\?+)?",
    re.IGNORECASE,
)
_HAS_LETTER = re.compile(r"[^\W\d_]")


def is_placeholder_location(value: str | None) -> bool:
    """True for empty / non-informative ATS location strings (``N/A``, ``LOCATION``...)."""
    text = clean_location_text(value or "").strip(" ,;:-–—()[]")
    return not text or bool(_PLACEHOLDER.fullmatch(text)) or not _HAS_LETTER.search(text)


def display_location(
    location_raw: str | None,
    additional_locations: Iterable[str] = (),
    *,
    country: str,
    hq_country: str | None = None,
    max_segments: int = 3,
) -> str:
    """Human-friendly location for README/dashboard, never a placeholder.

    Keeps the ATS ``location_raw`` (emoji-cleaned) when it is informative and European
    (or a bare remote marker). Otherwise shows the European segments found across all
    locations, falling back to the resolved ``country``.
    """
    if not is_placeholder_location(location_raw):
        cleaned = clean_location_text(location_raw or "")
        if _HQ_RE.search(fold(cleaned)) and not _HAS_LETTER.search(_HQ_RE.sub(" ", fold(cleaned))):
            return f"{country} (HQ)"
        if _is_remote_only(cleaned) or any(
            classify_segment(s, hq_country).countries for s in split_segments([cleaned])
        ):
            return cleaned
    european = [
        s
        for s in split_segments([location_raw, *additional_locations])
        if not is_placeholder_location(s) and classify_segment(s, hq_country).countries
    ]
    if not european:
        return country
    shown = "; ".join(european[:max_segments])
    extra = len(european) - max_segments
    return f"{shown} (+{extra} more)" if extra > 0 else shown
