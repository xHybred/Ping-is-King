"""One name per region, whichever source described it.

Lookups return ISO codes, the public lists return full or nested names, and
some leave the subdivision out. Without a single spelling the same city ends
up under several regions, and allowing one of them still blocks the others.
"""

from __future__ import annotations

import unicodedata

US_STATES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR",
    "California": "CA", "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE",
    "District of Columbia": "DC", "Florida": "FL", "Georgia": "GA", "Hawaii": "HI",
    "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS",
    "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD",
    "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS",
    "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV",
    "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY",
    "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK",
    "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI",
    "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX",
    "Utah": "UT", "Vermont": "VT", "Virginia": "VA", "Washington": "WA",
    "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
}

CA_PROVINCES = {
    "Alberta": "AB", "British Columbia": "BC", "Manitoba": "MB",
    "New Brunswick": "NB", "Newfoundland and Labrador": "NL",
    "Northwest Territories": "NT", "Nova Scotia": "NS", "Nunavut": "NU",
    "Ontario": "ON", "Prince Edward Island": "PE", "Quebec": "QC",
    "Saskatchewan": "SK", "Yukon": "YT",
}

# Small enough to be a single region, so the subdivision is dropped.
SINGLE_REGION = {"BH", "HK", "LU", "MC", "MO", "SG"}

# country -> (code, name, other codes and names, cities listed without a region)
_REGIONS: dict[str, tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...]] = {
    "AE": (("DU", "Dubai", (), ("Dubai",)),),
    "AT": (
        ("9", "Vienna", ("State of Vienna", "Wien"), ("Vienna",)),
        ("3", "Lower Austria", (), ()),
        ("4", "Upper Austria", (), ()),
        ("6", "Styria", (), ()),
    ),
    "AU": (
        ("NSW", "New South Wales", (), ("Sydney", "Alexandria")),
        ("VIC", "Victoria", (), ("Melbourne",)),
        ("QLD", "Queensland", (), ("Brisbane",)),
        ("WA", "Western Australia", (), ("Perth",)),
    ),
    "BE": (
        ("BRU", "Brussels Capital", ("Brussels", "Brussels-Capital Region"), ("Brussels",)),
    ),
    "BR": (("SP", "São Paulo", (), ("São Paulo", "Osasco")),),
    "CH": (
        ("ZH", "Zurich", ("Zürich",), ("Zurich",)),
        ("GE", "Geneva", ("Genève",), ("Geneva",)),
    ),
    "CL": (
        (
            "RM",
            "Santiago Metropolitan",
            ("Santiago Metropolitan Region", "Región Metropolitana de Santiago"),
            ("Santiago",),
        ),
    ),
    "DE": (
        ("HE", "Hesse", ("Hessen",), ("Frankfurt", "Frankfurt am Main")),
        ("SN", "Saxony", ("Sachsen",), ()),
        ("NW", "North Rhine-Westphalia", ("Nordrhein-Westfalen",), ()),
        ("BY", "Bavaria", ("Bayern",), ("Munich", "Nuremberg")),
        ("BE", "Berlin", ("Land Berlin",), ("Berlin",)),
    ),
    "ES": (
        ("MD", "Madrid", ("M", "Comunidad de Madrid", "Community of Madrid"), ("Madrid",)),
    ),
    "FI": (
        ("02", "South Karelia", ("South Karelia Region",), ("Lappeenranta",)),
        ("18", "Uusimaa", (), ("Helsinki",)),
    ),
    "FR": (
        (
            "IDF",
            "Île-de-France",
            ("75", "93", "J"),
            ("Paris", "Aubervilliers"),
        ),
        ("GES", "Grand Est", ("67",), ("Strasbourg",)),
        ("PAC", "Provence-Alpes-Côte d'Azur", ("13",), ("Marseille",)),
    ),
    "GB": (
        ("ENG", "England", ("LND", "MAN", "SLG", "WNM"), ("London", "Manchester", "Slough")),
        ("SCT", "Scotland", (), ("Edinburgh", "Glasgow")),
        ("WLS", "Wales", (), ("Cardiff",)),
        ("NIR", "Northern Ireland", (), ("Belfast",)),
    ),
    "ID": (("JK", "Jakarta", ("Special Capital Region of Jakarta",), ("Jakarta",)),),
    "IE": (("L", "Leinster", ("D",), ("Dublin",)),),
    "IL": (("TA", "Tel Aviv", ("Tel Aviv District",), ("Tel Aviv",)),),
    "IN": (
        ("MH", "Maharashtra", (), ("Mumbai",)),
        ("KA", "Karnataka", (), ("Bangalore", "Bengaluru")),
        ("DL", "Delhi", ("National Capital Territory of Delhi",), ("Delhi", "New Delhi")),
        ("TN", "Tamil Nadu", (), ("Chennai",)),
    ),
    "IT": (
        ("25", "Lombardy", ("MI", "Lombardia"), ("Milan",)),
        ("21", "Piedmont", ("TO", "Piemonte"), ("Turin",)),
    ),
    "JP": (
        ("13", "Tokyo", (), ("Tokyo",)),
        ("27", "Osaka", ("Ōsaka",), ("Osaka",)),
    ),
    "KR": (
        ("11", "Seoul", (), ("Seoul",)),
        ("41", "Gyeonggi-do", ("Gyeonggi",), ()),
    ),
    "MX": (("QUE", "Querétaro", (), ("Querétaro",)),),
    "NL": (
        (
            "NH",
            "North Holland",
            ("Noord-Holland", "Provincie Noord-Holland"),
            ("Amsterdam",),
        ),
        ("NB", "North Brabant", ("Noord-Brabant",), ()),
        ("ZH", "South Holland", ("Zuid-Holland",), ("Rotterdam", "The Hague")),
        ("GR", "Groningen", (), ()),
    ),
    "PL": (
        (
            "14",
            "Mazovia",
            ("Masovian Voivodeship", "Masovia", "Mazowieckie"),
            ("Warsaw",),
        ),
    ),
    "QA": (("DA", "Doha", ("Baladiyat ad Dawhah",), ("Doha",)),),
    "SA": (
        ("04", "Eastern Province", (), ("Dammam",)),
        ("01", "Riyadh Region", ("Riyadh",), ("Riyadh",)),
    ),
    "SE": (
        ("AB", "Stockholm County", ("Stockholm",), ("Stockholm", "Spånga")),
        ("X", "Gävleborg County", ("Gävleborg",), ("Gävle",)),
    ),
    "TW": (("TPE", "Taipei", ("Taipei City",), ("Taipei",)),),
    "ZA": (
        ("GP", "Gauteng", (), ("Johannesburg", "Isando")),
        ("WC", "Western Cape", (), ("Cape Town",)),
    ),
}


def _fold(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in plain if not unicodedata.combining(c)).strip().casefold()


def _build() -> tuple[dict, dict]:
    regions: dict[tuple[str, str], tuple[str, str]] = {}
    cities: dict[tuple[str, str], tuple[str, str]] = {}
    for country, table in (("US", US_STATES), ("CA", CA_PROVINCES)):
        for name, code in table.items():
            for alias in (code, name):
                regions[country, _fold(alias)] = (code, name)
    for country, rows in _REGIONS.items():
        for code, name, aliases, places in rows:
            for alias in (code, name, *aliases):
                regions[country, _fold(alias)] = (code, name)
            for place in places:
                cities[country, _fold(place)] = (code, name)
    return regions, cities


_BY_REGION, _BY_CITY = _build()


def canonical(
    country_code: str, code: str, name: str = "", city: str = ""
) -> tuple[str, str]:
    """Return the (code, name) every source shares for this region."""
    country = (country_code or "").upper()
    code, name = (code or "").strip(), (name or "").strip()
    if country in SINGLE_REGION:
        return "", ""
    # Lists nest districts: "England, City of London".
    for candidate in (code, name, code.split(",")[0], name.split(",")[0]):
        found = _BY_REGION.get((country, _fold(candidate)))
        if candidate and found:
            return found
    if not code and not name:
        return _BY_CITY.get((country, _fold(city)), ("", ""))
    return code or name, name or code


# Lookup services put many northern Virginia datacenters in Washington, DC. No
# game host has one in the city itself.
DC_KEY = "US-DC"
DC_PLACE = ("Ashburn", "Virginia", "VA", 39.04, -77.49)


def canonical_key(key: str) -> str:
    """Rewrite a saved ``CC-region`` key to the current spelling."""
    if key == DC_KEY:
        return "US-VA"
    country, dash, code = key.partition("-")
    if not dash:
        return key
    code, _ = canonical(country, code)
    return f"{country}-{code}".rstrip("-")


def canonical_cluster(key: str) -> str:
    """Rewrite a saved ``CC|region|city`` key to the current spelling."""
    parts = key.split("|")
    if len(parts) != 3:
        return key
    if parts[:2] == ["US", "DC"]:
        return "US|VA|Ashburn"
    code, _ = canonical(parts[0], parts[1], city=parts[2])
    return f"{parts[0]}|{code}|{parts[2]}"
