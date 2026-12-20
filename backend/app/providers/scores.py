"""Public 365Scores football schedules. Bounded date slices shared by selected leagues."""
import asyncio
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from .base import ProviderError, PublicProvider

# Reviewed identities shared with the existing UEFA club feed. No name-based merging.
ESPN_CLUBS = {
    "2276": "10834", "2220": "11505", "1796": "11706", "579": "13083", "16037": "17856",
    "29362": "19246", "48879": "20024", "14390": "20025", "29716": "20028", "1906": "20301",
    "6913": "20703", "7528": "20710", "50201": "21922", "49773": "21943", "2273": "22281",
    "8957": "2290", "10564": "2528", "1978": "2980", "2211": "2990", "1147": "3024",
    "1827": "3101", "2345": "3362", "1788": "433", "2249": "489", "2277": "490",
    "1955": "493", "1789": "494", "1980": "510", "2112": "521", "1823": "572",
    "2245": "597", "2262": "617", "1982": "620", "6020": "622", "1155": "7672",
    "1831": "7853", "1800": "7922", "2048": "8089", "1935": "8169", "1824": "909",
    "1985": "987", "7521": "10414", "1139": "2722",
    # Promoted and relegated clubs with existing ESPN history. Reserve sides keep their own IDs.
    "11": "306", "113": "371", "12": "379", "15": "380", "20": "398", "21": "376",
    "22": "375", "49": "301", "9": "373", "24": "388", "138": "6832", "141": "95",
    "142": "84", "148": "90", "152": "99", "159": "3747", "163": "3842", "167": "98",
    "175": "9812", "193": "92", "9242": "17534", "137": "87", "230": "2734",
    "237": "2574", "268": "3240", "290": "4050", "293": "4007", "308": "17530",
    "316": "119", "248": "3956", "263": "4056", "254": "4057", "335": "133",
    "339": "138", "343": "121", "359": "270", "366": "3307", "418": "10388",
    "430": "7884", "434": "6418", "454": "3812", "342": "129", "468": "2697",
    "474": "178", "484": "177", "486": "165", "490": "3171", "491": "274",
    "494": "2503", "488": "170", "499": "3243",
}


# These high-volume calendars need their own batch to stay below the feed page limit.
EXTRA_LEAGUES = {"1", "2", "12", "7865", "18", "6168", "26", "34", "36", "357", "649"}

# The feed also puts some fourth-tier games under 357. A club's current
# mainCompetitionId alone cannot determine the division for a past season.
FRENCH_THIRD = {
    2025: {520, 6068, 85051, 55098, 7057, 7039, 529, 475, 16844, 26276, 483, 7566, 502, 498, 473, 66793, 7041},
    2026: {489, 26276, 11332, 7041, 85051, 497, 6068, 6021, 529, 7566, 55098, 7057, 520, 7039, 475, 473, 16844, 78447},
}


def league_round(game, code, year):
    if code not in EXTRA_LEAGUES:
        return True
    if game.get("stageNum") != 1 or (not game.get("roundNum") and code != "357"):
        return False
    if code == "357":
        clubs = FRENCH_THIRD.get(year)
        for side in ("homeCompetitor", "awayCompetitor"):
            team = game.get(side) or {}
            if not isinstance(team, dict):
                return False
            if (team.get("id") not in clubs if clubs else team.get("mainCompetitionId") != 357):
                return False
    return True


def identifier(value):
    if type(value) is not int or not 0 < value < 10**16:
        raise ValueError("invalid id")
    return str(value)


def quotes(game):
    line = game.get("odds")
    if not isinstance(line, dict) or line.get("gameId") != game["id"] or line.get("lineTypeId") != 1:
        return None
    try:
        name = line["bookmaker"]["name"]
        if not isinstance(name, str) or not name.strip() or line["bookmaker"]["id"] != line["bookmakerId"]:
            return None
        prices = {}
        for option in line["options"]:
            price = option["rate"]["decimal"]
            if (option.get("bookmakerId", line["bookmakerId"]) != line["bookmakerId"]
                    or type(price) not in (float, int) or not 1 < price <= 1000):
                return None
            key = {"1": "P1", "X": "X", "2": "P2"}[option["name"]]
            prices[key] = price
        if len(prices) == len(line["options"]) == 3:
            return {"provider": name[:80], "prices": prices}
    except (TypeError, KeyError):
        return None


def normalize(game, code, now, simultaneous=1):
    if (game["sportId"] != 1 or identifier(game["competitionId"]) != code
            or game.get("isHomeAwayInverted")):
        raise ValueError("wrong contest")
    kickoff = datetime.fromisoformat(game["startTime"].replace("Z", "+00:00"))
    if not kickoff.tzinfo:
        raise ValueError("timezone required")
    kickoff = kickoff.astimezone(timezone.utc)
    group = game["statusGroup"]
    status = {
        "Ended": "final", "Scheduled": "scheduled", "Postponed": "postponed",
        "Cancelled": "cancelled", "Abandoned": "abandoned", "Suspended": "suspended",
    }.get(game["statusText"], "unknown")
    if group == 3 and status == "unknown":
        status = "live"
    if (status == "scheduled" and (group != 2 or kickoff < now - timedelta(hours=4))
            or status == "final" and (group != 4 or kickoff > now)):
        status = "unknown"
    # A whole distant round often has one placeholder time, usually 17:00 UTC.
    provisional = (status == "scheduled" and (game.get("isTimeTBD") or game.get("timeTBD")
                   or kickoff.hour == 0 and kickoff.minute == 0
                   or simultaneous >= 3 and kickoff > now + timedelta(days=14)))
    exact = not provisional and status not in {"postponed", "cancelled"}
    row = {
        "source_id": identifier(game["id"]), "competition_code": code, "status": status,
        "kickoff_utc": kickoff.isoformat() if exact else None, "date_only": not exact,
        "match_date": None if exact else kickoff.date().isoformat(), "original_kickoff": game["startTime"],
        "prematch_odds": quotes(game) if exact and status == "scheduled" and kickoff > now else None,
        "raw": game,
    }
    if status == "live" and game["statusText"].casefold() in {"half time", "halftime", "half-time"}:
        row["result_detail"] = {"period": "half_time"}
    for side in ("home", "away"):
        team = game[side + "Competitor"]
        name, score = team["name"], team.get("score")
        if (not isinstance(name, str) or not name.strip() or len(name) > 160
                or team.get("sportId") != 1 or team.get("gender", 1) != 1):
            raise ValueError("invalid team")
        row[side + "_id"] = identifier(team["id"])
        row[side + "_name"] = name.strip()
        valid = type(score) in (int, float) and 0 <= score <= 99 and int(score) == score
        if not valid and status == "final":
            raise ValueError("invalid score")
        row[side + "_goals"] = int(score) if valid and status in {"live", "final"} else None
    if row["home_id"] == row["away_id"]:
        raise ValueError("identical teams")
    return row


def windows(leagues, year):
    """Calendar years and split seasons overlap in June–December. Moldova starts in June."""
    first = date(year, 1 if "calendar_year" in leagues.values() else 6, 1)
    end = date(year + 1, 7 if "cross_year" in leagues.values() else 1, 1)
    while first < end:
        last = min(end, first + timedelta(days=14)) - timedelta(days=1)
        codes = [code for code, fmt in leagues.items() if
                 (first.year == year if fmt == "calendar_year" else last >= date(year, 6, 1))]
        for extra in (False, True):
            batch = [code for code in codes if (code in EXTRA_LEAGUES) == extra]
            if batch:
                yield first, last, batch
        first = last + timedelta(days=1)


def season_rows(games, code, year, fmt, now):
    calendar = fmt == "calendar_year"
    start = date(year, 1 if calendar else 6, 1)
    end = date(year + 1, 1 if calendar else 7, 1)
    candidates = []
    seasons = Counter()
    rejected = 0
    for game in games:
        try:
            day = date.fromisoformat(game["startTime"][:10])
            if not start <= day < end or not league_round(game, code, year):
                continue
            candidates.append((day, game))
            if game.get("seasonNum") and (calendar or date(year, 7, 1) <= day <= date(year, 12, 31)):
                seasons[game["seasonNum"]] += 1
        except (ValueError, KeyError, TypeError):
            rejected += 1
    number = seasons.most_common(1)[0][0] if seasons else None
    times = Counter(g["startTime"] for _, g in candidates)
    # Some leagues also spread a provisional round across several dates at exactly 17:00 UTC.
    def slot(g):
        return (str(g.get("seasonNum")), str(g.get("stageNum")), str(g.get("roundNum")), g["startTime"][11:])
    defaults = Counter(slot(g) for _, g in candidates if g.get("roundNum") and g["startTime"][11:16] == "17:00")
    rows = {}
    for day, game in candidates:
        # Sometimes a playoff or split stage (Malta) is missing a season number.
        if number and game.get("seasonNum") not in (None, number):
            continue
        if not calendar and day.month == 6 and not (number and game.get("seasonNum") == number):
            continue
        try:
            row = normalize(game, code, now, max(times[game["startTime"]], defaults[slot(game)]))
            rows[row["source_id"]] = row
        except (AttributeError, KeyError, TypeError, ValueError):
            rejected += 1
    if code in EXTRA_LEAGUES:
        # A postponement can be superseded by another ID for the same round.
        by_round = {}
        priority = {"final": 4, "live": 3, "scheduled": 2, "postponed": 1}
        for row in rows.values():
            game = row["raw"]
            key = (game.get("groupNum"), game.get("roundNum"), row["home_id"], row["away_id"])
            old = by_round.get(key)
            if not old or priority.get(row["status"], 0) > priority.get(old["status"], 0):
                by_round[key] = row
        return list(by_round.values()), rejected
    return list(rows.values()), rejected


class ScoresProvider(PublicProvider):
    name = "365scores"
    base_url = ("https://webws.365scores.com/web/games/?appTypeId=5&langId=1&timezoneName=UTC"
                "&showOdds=true&userCountryId=1")

    async def batch(self, leagues, year, now, cancelled, progress=None):
        games = defaultdict(list)
        observations = {}
        failed = set()

        async def fetch(first, last, codes):
            url = (f"{self.base_url}&competitions={','.join(codes)}"
                   f"&startDate={first:%d/%m/%Y}&endDate={last:%d/%m/%Y}")
            try:
                data = await self._get_json(url)
                observed = datetime.now(timezone.utc).isoformat()
                if (not isinstance(data, dict) or not isinstance(data.get("competitions"), list)
                        or not isinstance(data.get("games", []), list) or data.get("paging", {}).get("nextPage")
                        or len(data.get("games", [])) >= 840):
                    raise ProviderError("365Scores: incomplete schedule page")
                valid = {str(c["id"]) for c in data["competitions"] if c["sportId"] == 1}
                for game in data.get("games", []):
                    key = str(game["competitionId"])
                    if key in codes and key in valid:
                        games[key].append(game)
                        observations[id(game)] = observed
            except (ProviderError, KeyError, TypeError, AttributeError):
                failed.update(codes)

        slices = list(windows(leagues, year))
        for index in range(0, len(slices), 3):
            if cancelled():
                return {}
            await asyncio.gather(*(fetch(*args) for args in slices[index:index + 3]))
            if progress:
                progress(min(index + 3, len(slices)), len(slices))
        result = {}
        for code, fmt in leagues.items():
            if code not in failed:
                rows, rejected = season_rows(games[code], code, year, fmt, now)
                for row in rows:
                    row["observed_at"] = observations[id(row["raw"])]
                result[code] = rows, rejected
        return result
