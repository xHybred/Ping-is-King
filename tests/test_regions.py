import pytest

from cod_region_filter.regions import canonical, canonical_cluster, canonical_key


@pytest.mark.parametrize(
    ("country", "code", "name", "city", "expected"),
    [
        ("US", "", "Ohio", "", "OH"),
        ("US", "OH", "Ohio", "", "OH"),
        ("DE", "Hesse", "Hesse", "Frankfurt", "HE"),
        ("GB", "", "England, City of London", "", "ENG"),
        ("GB", "LND", "", "London", "ENG"),
        ("FR", "", "Île-de-France, Paris Department", "", "IDF"),
        ("FR", "93", "", "", "IDF"),
        ("ES", "M", "", "", "MD"),
        ("IT", "", "Lombardy, Province of Milan", "", "25"),
        ("JP", "27", "Ōsaka", "", "27"),
        ("SG", "05", "South West", "Singapore", ""),
        ("HK", "HCW", "Central and Western District", "", ""),
        ("NL", "", "", "Amsterdam", "NH"),
        ("NO", "", "Oslo County", "", "Oslo County"),
        ("US", "", "", "", ""),
    ],
)
def test_sources_agree_on_one_code(country, code, name, city, expected):
    assert canonical(country, code, name, city)[0] == expected


def test_saved_rules_are_rewritten():
    assert canonical_key("DE-Hesse") == "DE-HE"
    assert canonical_key("SG-05") == "SG"
    assert canonical_key("US-VA") == "US-VA"
    assert canonical_key("US-DC") == "US-VA"
    assert canonical_cluster("US|DC|Washington") == "US|VA|Ashburn"
    assert canonical_key("XX") == "XX"
    assert canonical_cluster("GB|England, Brent|London") == "GB|ENG|London"
    assert canonical_cluster("broken") == "broken"
