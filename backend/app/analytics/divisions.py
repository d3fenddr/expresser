"""Season transitions within a domestic pyramid. No club names or cross-country joins."""
from collections import defaultdict
from dataclasses import dataclass
from math import log

from .strength import LeagueState, Strength

TIERS = {f"{country}.{level}": (country, level)
         for country in ("en", "es", "it", "de", "fr") for level in (1, 2, 3)}


def family(code):
    return TIERS.get(code, (code, None))[0]


def season(dt):
    return dt.year - int(dt.month < 7)


@dataclass(frozen=True)
class Parameters:
    # Differences in log goals per side between consecutive divisions.
    first_gap: float = 0.32
    second_gap: float = 0.22
    carry: float = 0.65
    experience: float = 15
    learning: float = 0.8
    entrant_gap: float = 0.28
    half_life: int = 440


class DivisionState(LeagueState):
    def __init__(self, tier, pyramid, params):
        super().__init__()
        self.tier = tier
        self.pyramid = pyramid
        self.params = params
        self.seasons = {}
        self.entrant_goals = {}

    def _adjustment(self, year):
        # Compare promoted clubs to incumbents in completed seasons only.
        # Shrink the log goal ratio towards the pooled prior with 100 games.
        games = scored = allowed = 0
        for previous in range(year - 3, year):
            if self.seasons.get(previous, 0) < 250:
                continue
            n, gf, ga = self.entrant_goals.get(previous, (0, 0, 0))
            games += n
            scored += gf
            allowed += ga
        gap = 0.5 * log((allowed + 1) / (scored + 1))
        return max(-0.12, min(0.12, (gap - self.params.entrant_gap) * games / (games + 100)))

    def _team(self, key, when, kickoff):
        own = self.teams.get(key)
        year = season(kickoff)
        if own and season(own.kickoff) >= year:
            return own.at(when, self.params.half_life)
        prior = None
        origin = None
        for level, league in self.pyramid.items():
            candidate = league.teams.get(key)
            if candidate and season(candidate.kickoff) == year - 1:
                if prior is None or candidate.kickoff > prior.kickoff:
                    prior, origin = candidate, level
        if origin == self.tier:
            return own.at(when, self.params.half_life)
        if prior is not None:
            # Use the last season only. Never resurrect a club's pre-relegation rating.
            p = self.params
            offsets = (0, p.first_gap, p.first_gap + p.second_gap)
            gap = offsets[self.tier - 1] - offsets[origin - 1]
            if self.tier == 1:
                gap -= self._adjustment(year)
            old = prior.at(when, p.half_life)
            carry = p.carry * min(1, old.weight / 12)
            return Strength(attack=carry * old.attack + gap, weakness=carry * old.weakness - gap,
                            previous_tier=origin, transition_season=year)
        # A missing prior season is ambiguous in the lower tiers. Only infer a
        # new top-flight entrant if this league has a substantial previous season.
        if self.tier == 1 and self.seasons.get(year - 1, 0) >= 250:
            penalty = self.params.entrant_gap + self._adjustment(year)
            return Strength(attack=-penalty, weakness=penalty, previous_tier=2,
                            transition_season=year, inferred=True)
        return own.at(when, self.params.half_life) if own else Strength()

    def update(self, m):
        super().update(m)
        year = season(m.kickoff)
        self.seasons[year] = self.seasons.get(year, 0) + 1
        if self.tier == 1:
            home = self.teams[m.home_id].transition_season == year
            away = self.teams[m.away_id].transition_season == year
            if home != away:
                n, gf, ga = self.entrant_goals.get(year, (0, 0, 0))
                x, y = (m.home_goals, m.away_goals) if home else (m.away_goals, m.home_goals)
                self.entrant_goals[year] = n + 1, gf + x, ga + y

    def _gain(self, team):
        # Smooth the first results without counting transferred strength as games.
        extra = self.params.experience if team.previous_tier and team.weight < 32 else 0
        return self.params.learning * (0.04 + 0.08 / (1 + (team.weight + extra) / 5))

    def _context(self, team, cutoff):
        if team.transition_season == season(cutoff):
            return {"from": team.previous_tier, "to": self.tier, "inferred": team.inferred}
        return None


def state_map(codes, params=Parameters()):
    states = defaultdict(LeagueState)
    pyramids = defaultdict(dict)
    for key, code in codes.items():
        if code in TIERS:
            country, level = TIERS[code]
            group = pyramids[country]
            states[str(key)] = group[level] = DivisionState(level, group, params)
    return states


class Replay:
    """One pass over results shared by predictions at non-decreasing cutoffs."""
    def __init__(self, rows, codes, params=Parameters()):
        self.states = state_map(codes, params)
        self.rows = sorted(rows, key=lambda m: (m.finalized_at, m.kickoff, m.home_id, m.away_id))
        self.pos = 0
        self.cutoff = None

    def at(self, cutoff):
        if self.cutoff and cutoff < self.cutoff:
            raise ValueError("cutoff moved backwards")
        self.cutoff = cutoff
        while self.pos < len(self.rows) and self.rows[self.pos].finalized_at < cutoff:
            m = self.rows[self.pos]
            self.states[m.competition_id].update(m)
            self.pos += 1
        return self.states
