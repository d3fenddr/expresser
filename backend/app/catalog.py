"""Reviewed eligibility rules and canonical competition catalog.

Provider support is tracked separately from eligibility.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import Competition, Country, Coverage


# UEFA Member Associations (55)
UEFA_COUNTRIES = {
    "AL": "Albania", "AD": "Andorra", "AM": "Armenia", "AT": "Austria", "AZ": "Azerbaijan",
    "BY": "Belarus", "BE": "Belgium", "BA": "Bosnia and Herzegovina", "BG": "Bulgaria", "HR": "Croatia",
    "CY": "Cyprus", "CZ": "Czechia", "DK": "Denmark", "ENG": "England", "EE": "Estonia",
    "FO": "Faroe Islands", "FI": "Finland", "FR": "France", "GE": "Georgia", "DE": "Germany",
    "GI": "Gibraltar", "GR": "Greece", "HU": "Hungary", "IS": "Iceland", "IE": "Ireland",
    "IL": "Israel", "IT": "Italy", "KZ": "Kazakhstan", "XK": "Kosovo", "LV": "Latvia",
    "LI": "Liechtenstein", "LT": "Lithuania", "LU": "Luxembourg", "MT": "Malta", "MD": "Moldova",
    "ME": "Montenegro", "NL": "Netherlands", "MK": "North Macedonia", "NIR": "Northern Ireland", "NO": "Norway",
    "PL": "Poland", "PT": "Portugal", "RO": "Romania", "RU": "Russia", "SM": "San Marino",
    "RS": "Serbia", "SCO": "Scotland", "SK": "Slovakia", "SI": "Slovenia", "ES": "Spain",
    "SE": "Sweden", "CH": "Switzerland", "TR": "Türkiye", "UA": "Ukraine", "WAL": "Wales"
}

# AFC Member Associations (selected key associations)
AFC_COUNTRIES = {
    "AF": "Afghanistan", "BH": "Bahrain", "BD": "Bangladesh", "BT": "Bhutan", "BN": "Brunei",
    "KH": "Cambodia", "CN": "China", "TW": "Chinese Taipei", "GU": "Guam", "HK": "Hong Kong",
    "IN": "India", "ID": "Indonesia", "IR": "Iran", "IQ": "Iraq", "JP": "Japan",
    "JO": "Jordan", "KP": "North Korea", "KR": "South Korea", "KW": "Kuwait", "KG": "Kyrgyzstan",
    "LA": "Laos", "LB": "Lebanon", "MO": "Macau", "MY": "Malaysia", "MV": "Maldives",
    "MN": "Mongolia", "MM": "Myanmar", "NP": "Nepal", "MP": "Northern Mariana Islands", "OM": "Oman",
    "PK": "Pakistan", "PS": "Palestine", "PH": "Philippines", "QA": "Qatar", "SA": "Saudi Arabia",
    "SG": "Singapore", "LK": "Sri Lanka", "SY": "Syria", "TJ": "Tajikistan", "TH": "Thailand",
    "TL": "Timor-Leste", "TM": "Turkmenistan", "AE": "United Arab Emirates", "UZ": "Uzbekistan", "VN": "Vietnam",
    "YE": "Yemen"
}

# CAF Eligible: South Africa only
CAF_COUNTRIES = {
    "ZA": "South Africa"
}

# Canonical Competitions: (code, name, country, type, provider, provider_code, season_format, data_status)
CANONICAL_COMPETITIONS = [
    # Top European Leagues
    ("de.1", "Bundesliga", "DE", "domestic_top", "openligadb", "bl1", "cross_year", "analytics_ready"),
    ("en.1", "Premier League", "ENG", "domestic_top", "openfootball", "en.1", "cross_year", "results_only"),
    ("es.1", "La Liga", "ES", "domestic_top", "openfootball", "es.1", "cross_year", "results_only"),
    ("it.1", "Serie A", "IT", "domestic_top", "openfootball", "it.1", "cross_year", "results_only"),
    ("fr.1", "Ligue 1", "FR", "domestic_top", "openfootball", "fr.1", "cross_year", "results_only"),
    ("nl.1", "Eredivisie", "NL", "domestic_top", "openfootball", "nl.1", "cross_year", "results_only"),
    ("pt.1", "Primeira Liga", "PT", "domestic_top", "openfootball", "pt.1", "cross_year", "results_only"),
    ("at.1", "Austrian Bundesliga", "AT", "domestic_top", "openfootball", "at.1", "cross_year", "results_only"),
    ("be.1", "Belgian Pro League", "BE", "domestic_top", "openfootball", "be.1", "cross_year", "results_only"),
    ("tr.1", "Süper Lig", "TR", "domestic_top", "openfootball", "tr.1", "cross_year", "results_only"),
    ("sco.1", "Scottish Premiership", "SCO", "domestic_top", "openfootball", "sco.1", "cross_year", "results_only"),
    ("gr.1", "Super League Greece", "GR", "domestic_top", "openfootball", "gr.1", "cross_year", "results_only"),
    ("ch.1", "Swiss Super League", "CH", "domestic_top", "365scores", "95", "cross_year", "fixtures_only"),
    ("dk.1", "Danish Superliga", "DK", "domestic_top", "365scores", "119", "cross_year", "fixtures_only"),
    ("no.1", "Eliteserien", "NO", "domestic_top", "365scores", "131", "calendar_year", "fixtures_only"),
    ("se.1", "Allsvenskan", "SE", "domestic_top", "365scores", "122", "calendar_year", "fixtures_only"),
    ("pl.1", "Ekstraklasa", "PL", "domestic_top", "365scores", "153", "cross_year", "fixtures_only"),
    ("cz.1", "Czech First League", "CZ", "domestic_top", "365scores", "117", "cross_year", "fixtures_only"),
    ("hr.1", "Croatian Football League", "HR", "domestic_top", "365scores", "158", "cross_year", "fixtures_only"),
    ("rs.1", "Serbian SuperLiga", "RS", "domestic_top", "365scores", "628", "cross_year", "fixtures_only"),
    ("ua.1", "Ukrainian Premier League", "UA", "domestic_top", "365scores", "129", "cross_year", "fixtures_only"),
    ("ru.1", "Russian Premier League", "RU", "domestic_top", "365scores", "89", "cross_year", "fixtures_only"),
    ("ro.1", "Romanian SuperLiga", "RO", "domestic_top", "365scores", "136", "cross_year", "fixtures_only"),
    ("hu.1", "Nemzeti Bajnokság I", "HU", "domestic_top", "365scores", "137", "cross_year", "fixtures_only"),
    ("bg.1", "Bulgarian First League", "BG", "domestic_top", "365scores", "163", "cross_year", "fixtures_only"),
    ("sk.1", "Slovak Super Liga", "SK", "domestic_top", "365scores", "145", "cross_year", "fixtures_only"),
    ("si.1", "Slovenian PrvaLiga", "SI", "domestic_top", "365scores", "170", "cross_year", "fixtures_only"),
    ("cy.1", "Cypriot First Division", "CY", "domestic_top", "365scores", "160", "cross_year", "fixtures_only"),
    ("il.1", "Israeli Premier League", "IL", "domestic_top", "365scores", "42", "cross_year", "fixtures_only"),
    ("az.1", "Azerbaijan Premier League", "AZ", "domestic_top", "365scores", "5618", "cross_year", "fixtures_only"),
    ("kz.1", "Kazakhstan Premier League", "KZ", "domestic_top", "365scores", "5455", "calendar_year", "fixtures_only"),
    ("ge.1", "Erovnuli Liga", "GE", "domestic_top", "365scores", "5628", "calendar_year", "fixtures_only"),
    ("am.1", "Armenian Premier League", "AM", "domestic_top", "365scores", "5640", "cross_year", "fixtures_only"),
    ("by.1", "Belarusian Premier League", "BY", "domestic_top", "365scores", "5444", "calendar_year", "fixtures_only"),
    ("al.1", "Kategoria Superiore", "AL", "domestic_top", "365scores", "5794", "cross_year", "fixtures_only"),
    ("ad.1", "Primera Divisió", "AD", "domestic_top", "365scores", "407", "cross_year", "fixtures_only"),
    ("ba.1", "Premier League of Bosnia and Herzegovina", "BA", "domestic_top", "365scores", "5626", "cross_year", "fixtures_only"),
    ("gi.1", "Gibraltar Football League", "GI", "domestic_top", "365scores", "5805", "cross_year", "fixtures_only"),
    ("xk.1", "Football Superleague of Kosovo", "XK", "domestic_top", "365scores", "6803", "cross_year", "fixtures_only"),
    ("lu.1", "Luxembourg National Division", "LU", "domestic_top", "365scores", "6241", "cross_year", "fixtures_only"),
    ("mt.1", "Maltese Premier League", "MT", "domestic_top", "365scores", "5653", "cross_year", "fixtures_only"),
    ("me.1", "Montenegrin First League", "ME", "domestic_top", "365scores", "5565", "cross_year", "fixtures_only"),
    ("mk.1", "Macedonian First Football League", "MK", "domestic_top", "365scores", "5632", "cross_year", "fixtures_only"),
    ("sm.1", "Campionato Sammarinese", "SM", "domestic_top", "365scores", "7734", "cross_year", "fixtures_only"),
    ("wal.1", "Cymru Premier", "WAL", "domestic_top", "365scores", "5577", "cross_year", "fixtures_only"),
    ("nir.1", "NIFL Premiership", "NIR", "domestic_top", "365scores", "5511", "cross_year", "fixtures_only"),
    ("md.1", "Moldovan Super Liga", "MD", "domestic_top", "365scores", "5103", "cross_year", "fixtures_only"),
    ("ie.1", "League of Ireland Premier Division", "IE", "domestic_top", "365scores", "68", "calendar_year", "fixtures_only"),
    ("is.1", "Icelandic Premier League", "IS", "domestic_top", "365scores", "143", "calendar_year", "fixtures_only"),
    ("fi.1", "Veikkausliiga", "FI", "domestic_top", "365scores", "126", "calendar_year", "fixtures_only"),
    ("lv.1", "Latvian Higher League", "LV", "domestic_top", "365scores", "165", "calendar_year", "fixtures_only"),
    ("lt.1", "A Lyga", "LT", "domestic_top", "365scores", "166", "calendar_year", "fixtures_only"),
    ("fo.1", "Faroe Islands Premier League", "FO", "domestic_top", "365scores", "5825", "calendar_year", "fixtures_only"),
    ("ee.1", "Meistriliiga", "EE", "domestic_top", "365scores", "5604", "calendar_year", "fixtures_only"),

    # Second and third league tiers only. National cups have separate provider IDs.
    ("en.2", "EFL Championship", "ENG", "domestic_lower", "365scores", "1", "cross_year", "fixtures_only"),
    ("en.3", "EFL League One", "ENG", "domestic_lower", "365scores", "2", "cross_year", "fixtures_only"),
    ("es.2", "Segunda División", "ES", "domestic_lower", "365scores", "12", "cross_year", "fixtures_only"),
    ("es.3", "Primera Federación", "ES", "domestic_lower", "365scores", "7865", "cross_year", "fixtures_only"),
    ("it.2", "Serie B", "IT", "domestic_lower", "365scores", "18", "cross_year", "fixtures_only"),
    ("it.3", "Serie C", "IT", "domestic_lower", "365scores", "6168", "cross_year", "fixtures_only"),
    ("de.2", "2. Bundesliga", "DE", "domestic_lower", "365scores", "26", "cross_year", "fixtures_only"),
    ("de.3", "3. Liga", "DE", "domestic_lower", "365scores", "34", "cross_year", "fixtures_only"),
    ("fr.2", "Ligue 2", "FR", "domestic_lower", "365scores", "36", "cross_year", "fixtures_only"),
    ("fr.3", "Championnat National", "FR", "domestic_lower", "365scores", "357", "cross_year", "fixtures_only"),

    # Top Asian Leagues
    ("sa.1", "Saudi Pro League", "SA", "domestic_top", "365scores", "649", "cross_year", "fixtures_only"),
    ("jp.1", "J1 League", "JP", "domestic_top", None, None, "calendar_year", "unsupported"),
    ("kr.1", "K League 1", "KR", "domestic_top", None, None, "calendar_year", "unsupported"),
    ("ae.1", "UAE Pro League", "AE", "domestic_top", None, None, "cross_year", "unsupported"),
    ("qa.1", "Qatar Stars League", "QA", "domestic_top", None, None, "cross_year", "unsupported"),
    ("ir.1", "Persian Gulf Pro League", "IR", "domestic_top", None, None, "cross_year", "unsupported"),
    ("uz.1", "Uzbekistan Super League", "UZ", "domestic_top", None, None, "calendar_year", "unsupported"),
    ("cn.1", "Chinese Super League", "CN", "domestic_top", None, None, "calendar_year", "unsupported"),

    # South Africa
    ("za.1", "South African Premiership", "ZA", "domestic_top", None, None, "cross_year", "unsupported"),

    # International Club Competitions
    ("uefa.cl", "UEFA Champions League", None, "international_club", "openfootball", "uefa.cl", "cross_year", "results_only"),
    ("uefa.el", "UEFA Europa League", None, "international_club", "espn", "uefa.europa", "cross_year", "fixtures_only"),
    ("uefa.ecl", "UEFA Conference League", None, "international_club", "espn", "uefa.europa.conf", "cross_year", "fixtures_only"),
    ("afc.cl", "AFC Champions League Elite", None, "international_club", None, None, "cross_year", "unsupported"),

    # National Team Competitions
    ("fifa.wc", "FIFA World Cup", None, "national_team", None, None, "calendar_year", "unsupported"),
    ("uefa.euro", "UEFA European Championship", None, "national_team", "openligadb", "em2024", "calendar_year", "results_only"),
    ("uefa.nl", "UEFA Nations League", None, "national_team", None, None, "cross_year", "unsupported"),
    ("afc.asiancup", "AFC Asian Cup", None, "national_team", None, None, "calendar_year", "unsupported"),
]


COMPETITION_NAMES = {code: name for code, name, *_ in CANONICAL_COMPETITIONS}


def display_report(report: dict) -> dict:
    """Translate archived labels on read so saved evaluations remain immutable."""
    result = report.copy()
    code = result.get("competition_code")
    for key in ("competition", "competition_name", "decision_reason", "warning"):
        value = result.get(key)
        if not isinstance(value, str) or not any("\u0400" <= ch <= "\u04ff" for ch in value):
            continue
        if key in {"competition", "competition_name"}:
            # Older Bundesliga reports predate competition IDs.
            result[key] = "Bundesliga" if value == "Бундеслига" else COMPETITION_NAMES.get(code, "Legacy competition")
        elif key == "decision_reason" and result.get("promoted"):
            result[key] = "The archived model passed the evaluation criteria in use at that time."
        else:
            result[key] = "Legacy evaluation. Re-run the analysis for current diagnostics."
    return result


def seed_catalog(db: Session) -> None:
    countries = {row.code: row for row in db.scalars(select(Country))}
    for confederation, countries_dict in (
        ("UEFA", UEFA_COUNTRIES),
        ("AFC", AFC_COUNTRIES),
        ("CAF", CAF_COUNTRIES),
    ):
        for code, name in countries_dict.items():
            country = countries.get(code)
            if not country:
                db.add(Country(code=code, name=name, confederation=confederation, eligible=True))
            else:
                country.name = name
                country.confederation = confederation
                country.eligible = True
    db.flush()

    competitions = {row.code: row for row in db.scalars(select(Competition))}
    covered = set(db.scalars(select(Coverage.competition_id).distinct()))
    for code, name, country, kind, provider, provider_code, season_format, _ in CANONICAL_COMPETITIONS:
        comp = competitions.get(code)
        if not comp:
            db.add(Competition(
                code=code,
                name=name,
                country=country,
                type=kind,
                eligible=True,
                data_status="unsupported",  # Coverage changes only after a successful real fetch.
                provider=provider,
                provider_code=provider_code,
                season_format=season_format,
            ))
        else:
            comp.name = name
            comp.country = country
            comp.type = kind
            comp.eligible = True
            comp.season_format = season_format
            if provider:
                comp.provider = provider
                comp.provider_code = provider_code
            if comp.id not in covered:
                comp.data_status = "unsupported"
    db.commit()
