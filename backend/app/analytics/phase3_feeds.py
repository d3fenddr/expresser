"""Allowlisted live source translation. The feed timestamps keep their original meanings."""

from datetime import timedelta
from hashlib import sha256

from ..providers.openligadb import OpenLigaDBProvider
from .research_store import canonical_json, instant

LEAGUES = {"ffb1": ("de.w.1", 14), "bl1": ("statsbomb-open:9", 18)}
OPEN_LIGA = "https://api.openligadb.de"
ODDS_API = "https://api.the-odds-api.com"
ODDS_SPORTS = frozenset({"soccer_germany_bundesliga", "soccer_epl", "soccer_spain_la_liga"})
SOURCE_ATTRIBUTION = "Data from OpenLigaDB (www.openligadb.de), licensed under ODbL 1.0"


def openliga_rows(body, league, year, now, group=None):
    if not isinstance(body, list) or not body:
        raise ValueError("expected a nonempty OpenLigaDB snapshot")
    league_key, clubs = LEAGUES[league]
    expected = clubs * (clubs - 1) if group is None else clubs // 2
    if len(body) > expected or len(body) < expected * 0.85:
        raise ValueError("OpenLigaDB snapshot outside reviewed coverage bounds")
    result, seen = [], set()
    for raw in body:
        row = OpenLigaDBProvider._normalize(raw, league, year)
        kickoff = instant(row["kickoff_utc"])
        round_number = raw["group"]["groupOrderID"]
        if (row["source_id"] in seen or not row["source_id"].isdigit() or type(round_number) is not int
                or round_number <= 0 or (group is not None and round_number != group)
                or not all(row[name].isdigit() for name in ("home_id", "away_id"))
                or row["home_id"] == row["away_id"] or kickoff.year not in (year, year + 1)):
            raise ValueError("invalid or duplicate source fixture identity")
        seen.add(row["source_id"])
        fixture = {"provider": "openligadb", "source_id": row["source_id"], "competition_key": league_key,
                   "season_key": f"{league_key}:{year}", "home_key": f"openligadb:{league}:{row['home_id']}",
                   "away_key": f"openligadb:{league}:{row['away_id']}"}
        version = sha256(canonical_json([row["source_id"], row["kickoff_utc"], row["status"],
                                        row["home_goals"], row["away_goals"], round_number]).encode()).hexdigest()
        base = {"fixture": fixture, "source": "openligadb", "source_id": row["source_id"],
                "version": version, "license_class": "ODbL-1.0"}
        receipt = None
        if row["status"] == "final" and kickoff < now:
            receipt = {**base, "kind": "regulation_result", "payload": {
                "scheduled_kickoff_utc": kickoff.isoformat(), "match_date": kickoff.date().isoformat(),
                "score": [row["home_goals"], row["away_goals"]], "regulation_score": True,
            }}
        elif row["status"] == "scheduled" and kickoff > now:
            receipt = {**base, "kind": "schedule", "effective_at": kickoff.isoformat(),
                       "payload": {"status": "scheduled", "clock": "scheduled_utc"}}
        result.append({"fixture": fixture, "kickoff": kickoff.isoformat(), "round": round_number,
                       "status": row["status"], "receipt": receipt, "source_payload_end_state": version})
    return result


def ready_rounds(snapshot, now):
    """Refresh nearby schedules and final-score corrections before far-off rounds."""
    window = (now - timedelta(days=4), now + timedelta(days=8))
    due = [m for m in snapshot if window[0] <= instant(m["kickoff"]) <= window[1]]
    if due:
        return sorted({m["round"] for m in due})
    future = [m for m in snapshot if instant(m["kickoff"]) > now]
    first = min(future, key=lambda m: m["kickoff"], default=None)
    return [first["round"]] if first else []


def _outcomes(market, event):
    if market["key"] == "h2h":
        lookup = {event["home_team"]: "home", "Draw": "draw", event["away_team"]: "away"}
        outcomes = {lookup[x["name"]]: x["price"] for x in market["outcomes"] if x["name"] in lookup}
        return "market", outcomes if set(outcomes) == {"home", "draw", "away"} else {}
    if market["key"] == "totals":
        totals = {}
        for x in market["outcomes"]:
            if x["point"] not in (0.5, 1.5, 2.5, 3.5, 4.5) or x["name"] not in ("Over", "Under"):
                continue
            totals.setdefault(str(x["point"]), {})[x["name"].lower()] = x["price"]
        return "market_totals", {line: odds for line, odds in totals.items() if set(odds) == {"over", "under"}}
    return None, {}


def odds_rows(body, sport, links, now):
    """Only link explicitly reviewed event IDs with exact participants and scheduled start."""
    if not isinstance(body, list):
        raise TypeError("invalid odds snapshot")
    receipts, mismatches = [], 0
    for event in body:
        link = links.get(event["id"])
        if link is None:
            mismatches += 1
            continue
        stamp = instant(event["commence_time"])
        if (event["sport_key"] != sport or stamp <= now or stamp != instant(link["scheduled_kickoff"])
                or (event["home_team"], event["away_team"]) != (link["home_team"], link["away_team"])):
            mismatches += 1
            continue
        for book in event["bookmakers"]:
            for market in book["markets"]:
                kind, prices = _outcomes(market, event)
                if kind is None:
                    continue
                issue = instant(market.get("last_update") or book["last_update"])
                if issue > now:
                    mismatches += 1
                    continue
                receipts.append({"fixture": link["fixture"], "kind": kind, "source": "the-odds-api",
                                 "source_id": f"{event['id']}:{book['key']}", "version": "odds-v4",
                                 "effective_at": stamp.isoformat(), "issued_at": issue.isoformat(),
                                 "license_class": "odds-api-terms", "payload": {
                                     "prices": prices, "bookmaker": book["key"], "withdrawn": not prices,
                                 }})
    return receipts, mismatches


def offer_key(row):
    return row["fixture"]["provider"], row["fixture"]["source_id"], row["kind"], row["source_id"]


def withdrawals(previous, current, now):
    """A complete successful snapshot can retire absent streams without an invented issue clock."""
    present = {offer_key(row) for row in current}
    return [{**row, "issued_at": None, "payload": {
        "prices": {}, "bookmaker": row["payload"]["bookmaker"], "withdrawn": True,
        "reason": "absent_from_successful_snapshot",
    }} for row in previous if offer_key(row) not in present and instant(row["effective_at"]) > now]
