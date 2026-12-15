"""Record point-in-time observations and repair tournament labels in place.

The 2024 tournament review used UEFA's results, including the extra-time flags.
https://www.uefa.com/uefaeuro/history/news/0275-151eb1c333ea-d30deec67b13-1000--uefa-euro-2024-results-when-and-where-were-the-matches/
"""

import sqlalchemy as sa
from alembic import op


revision = "e49f72ab130d"
down_revision = "4bc672fb12ce"
branch_labels = None
depends_on = None

_CLOCKS = ("schedule_observed_at", "result_observed_at", "odds_observed_at", "actual_kickoff_utc", "published_at")
# Frozen release labels. Never consult a later application catalog from this migration.
_COUNTRIES = {
    "AL": "Albania", "AD": "Andorra", "AM": "Armenia",
    "AT": "Austria", "AZ": "Azerbaijan", "BY": "Belarus",
    "BE": "Belgium", "BA": "Bosnia and Herzegovina", "BG": "Bulgaria",
    "HR": "Croatia", "CY": "Cyprus", "CZ": "Czechia",
    "DK": "Denmark", "ENG": "England", "EE": "Estonia",
    "FO": "Faroe Islands", "FI": "Finland", "FR": "France",
    "GE": "Georgia", "DE": "Germany", "GI": "Gibraltar",
    "GR": "Greece", "HU": "Hungary", "IS": "Iceland",
    "IE": "Ireland", "IL": "Israel", "IT": "Italy",
    "KZ": "Kazakhstan", "XK": "Kosovo", "LV": "Latvia",
    "LI": "Liechtenstein", "LT": "Lithuania", "LU": "Luxembourg",
    "MT": "Malta", "MD": "Moldova", "ME": "Montenegro",
    "NL": "Netherlands", "MK": "North Macedonia", "NIR": "Northern Ireland",
    "NO": "Norway", "PL": "Poland", "PT": "Portugal",
    "RO": "Romania", "RU": "Russia", "SM": "San Marino",
    "RS": "Serbia", "SCO": "Scotland", "SK": "Slovakia",
    "SI": "Slovenia", "ES": "Spain", "SE": "Sweden",
    "CH": "Switzerland", "TR": "Türkiye", "UA": "Ukraine",
    "WAL": "Wales", "AF": "Afghanistan", "BH": "Bahrain",
    "BD": "Bangladesh", "BT": "Bhutan", "BN": "Brunei",
    "KH": "Cambodia", "CN": "China", "TW": "Chinese Taipei",
    "GU": "Guam", "HK": "Hong Kong", "IN": "India",
    "ID": "Indonesia", "IR": "Iran", "IQ": "Iraq",
    "JP": "Japan", "JO": "Jordan", "KP": "North Korea",
    "KR": "South Korea", "KW": "Kuwait", "KG": "Kyrgyzstan",
    "LA": "Laos", "LB": "Lebanon", "MO": "Macau",
    "MY": "Malaysia", "MV": "Maldives", "MN": "Mongolia",
    "MM": "Myanmar", "NP": "Nepal", "MP": "Northern Mariana Islands",
    "OM": "Oman", "PK": "Pakistan", "PS": "Palestine",
    "PH": "Philippines", "QA": "Qatar", "SA": "Saudi Arabia",
    "SG": "Singapore", "LK": "Sri Lanka", "SY": "Syria",
    "TJ": "Tajikistan", "TH": "Thailand", "TL": "Timor-Leste",
    "TM": "Turkmenistan", "AE": "United Arab Emirates", "UZ": "Uzbekistan",
    "VN": "Vietnam", "YE": "Yemen", "ZA": "South Africa",
}
_COMPETITIONS = {
    "de.1": "Bundesliga", "en.1": "Premier League", "es.1": "La Liga",
    "it.1": "Serie A", "fr.1": "Ligue 1", "nl.1": "Eredivisie",
    "pt.1": "Primeira Liga", "at.1": "Austrian Bundesliga", "be.1": "Belgian Pro League",
    "tr.1": "Süper Lig", "sco.1": "Scottish Premiership", "gr.1": "Super League Greece",
    "ch.1": "Swiss Super League", "dk.1": "Danish Superliga", "no.1": "Eliteserien",
    "se.1": "Allsvenskan", "pl.1": "Ekstraklasa", "cz.1": "Czech First League",
    "hr.1": "Croatian Football League", "rs.1": "Serbian SuperLiga", "ua.1": "Ukrainian Premier League",
    "ru.1": "Russian Premier League", "ro.1": "Romanian SuperLiga", "hu.1": "Nemzeti Bajnokság I",
    "bg.1": "Bulgarian First League", "sk.1": "Slovak Super Liga", "si.1": "Slovenian PrvaLiga",
    "cy.1": "Cypriot First Division", "il.1": "Israeli Premier League", "az.1": "Azerbaijan Premier League",
    "kz.1": "Kazakhstan Premier League", "ge.1": "Erovnuli Liga", "am.1": "Armenian Premier League",
    "by.1": "Belarusian Premier League", "al.1": "Kategoria Superiore", "ad.1": "Primera Divisió",
    "ba.1": "Premier League of Bosnia and Herzegovina", "gi.1": "Gibraltar Football League", "xk.1": "Football Superleague of Kosovo",
    "lu.1": "Luxembourg National Division", "mt.1": "Maltese Premier League", "me.1": "Montenegrin First League",
    "mk.1": "Macedonian First Football League", "sm.1": "Campionato Sammarinese", "wal.1": "Cymru Premier",
    "nir.1": "NIFL Premiership", "md.1": "Moldovan Super Liga", "ie.1": "League of Ireland Premier Division",
    "is.1": "Icelandic Premier League", "fi.1": "Veikkausliiga", "lv.1": "Latvian Higher League",
    "lt.1": "A Lyga", "fo.1": "Faroe Islands Premier League", "ee.1": "Meistriliiga",
    "en.2": "EFL Championship", "en.3": "EFL League One", "es.2": "Segunda División",
    "es.3": "Primera Federación", "it.2": "Serie B", "it.3": "Serie C",
    "de.2": "2. Bundesliga", "de.3": "3. Liga", "fr.2": "Ligue 2",
    "fr.3": "Championnat National", "sa.1": "Saudi Pro League", "jp.1": "J1 League",
    "kr.1": "K League 1", "ae.1": "UAE Pro League", "qa.1": "Qatar Stars League",
    "ir.1": "Persian Gulf Pro League", "uz.1": "Uzbekistan Super League", "cn.1": "Chinese Super League",
    "za.1": "South African Premiership", "uefa.cl": "UEFA Champions League", "uefa.el": "UEFA Europa League",
    "uefa.ecl": "UEFA Conference League", "afc.cl": "AFC Champions League Elite", "fifa.wc": "FIFA World Cup",
    "uefa.euro": "UEFA European Championship", "uefa.nl": "UEFA Nations League", "afc.asiancup": "AFC Asian Cup",
}
_EURO_COUNTRIES = {
    "139": "DE", "5271": "SCO", "1395": "HU",
    "38": "CH", "170": "ES", "146": "HR",
    "145": "IT", "6169": "AL", "1410": "PL",
    "147": "NL", "848": "SI", "758": "DK",
    "1404": "RS", "755": "ENG", "143": "RO",
    "3204": "UA", "2673": "BE", "763": "SK",
    "37": "AT", "144": "FR", "153": "TR",
    "6239": "GE", "149": "PT", "141": "CZ",
}


def upgrade():
    # Leave unknown publication and first-observation clocks NULL. A historical
    # kickoff, last poll or migration timestamp cannot establish any of them.
    for name in _CLOCKS:
        op.add_column("fixtures", sa.Column(name, sa.DateTime(timezone=True)))
    op.add_column("source_snapshots", sa.Column("observation", sa.JSON(none_as_null=True)))
    op.create_index("ix_fixture_comp_status_kickoff", "fixtures", ["competition_id", "status", "kickoff_utc"])
    op.create_index("ix_fixture_status_kickoff", "fixtures", ["status", "kickoff_utc"])
    op.create_table(
        "odds_snapshots",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("fixture_id", sa.Integer, sa.ForeignKey("fixtures.id"), nullable=False),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("source_id", sa.String(120), nullable=False),
        sa.Column("bookmaker", sa.String(80)),
        sa.Column("prices", sa.JSON, nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kickoff_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingestion_run_id", sa.Integer, sa.ForeignKey("ingestion_runs.id")),
    )
    op.create_index("ix_odds_fixture_observed", "odds_snapshots", ["fixture_id", "observed_at"])

    for table, names in (("countries", _COUNTRIES), ("competitions", _COMPETITIONS)):
        labels = sa.table(table, sa.column("code", sa.String), sa.column("name", sa.String))
        for code, name in names.items():
            op.execute(labels.update().where(labels.c.code == code).values(name=name))

    # Restrict the name repair to provider IDs participating exclusively in
    # this tournament. Keep every canonical ID and alias for historical joins.
    for source_id, country in _EURO_COUNTRIES.items():
        op.execute(sa.text("""
            UPDATE teams SET name = :name, country = :country, kind = 'national'
            WHERE id IN (SELECT canonical_id FROM provider_ids WHERE provider = 'openligadb'
                         AND entity_type = 'team' AND source_id = :source_id)
              AND EXISTS (SELECT 1 FROM fixtures f JOIN competitions c ON c.id = f.competition_id
                          WHERE c.code = 'uefa.euro' AND f.season = '2024'
                          AND teams.id IN (f.home_team_id, f.away_team_id))
              AND NOT EXISTS (SELECT 1 FROM fixtures f JOIN competitions c ON c.id = f.competition_id
                              WHERE c.type <> 'national_team' AND teams.id IN (f.home_team_id, f.away_team_id))
        """).bindparams(name=_COUNTRIES[country], country=country, source_id=source_id))
    # These provider scores include extra time or penalties. Retain the scores
    # for audit and preserve any existing conflict reason.
    op.execute("""
        UPDATE fixtures SET data_state = 'conflict', conflict_reason = 'regulation_score_unverified'
        WHERE provider = 'openligadb' AND season = '2024' AND data_state <> 'conflict'
          AND competition_id IN (SELECT id FROM competitions WHERE code = 'uefa.euro')
          AND source_id IN ('70039', '70041', '70044', '70045', '70047')
    """)


def downgrade():
    # Schema rollback leaves checked identities and quarantines intact.
    op.drop_index("ix_odds_fixture_observed", table_name="odds_snapshots")
    op.drop_table("odds_snapshots")
    op.drop_index("ix_fixture_status_kickoff", table_name="fixtures")
    op.drop_index("ix_fixture_comp_status_kickoff", table_name="fixtures")
    op.drop_column("source_snapshots", "observation")
    for name in reversed(_CLOCKS):
        op.drop_column("fixtures", name)
