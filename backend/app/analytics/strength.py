"""League-local attack and defensive vulnerability updated when results become available."""

from dataclasses import dataclass, replace
from datetime import datetime
from math import exp, log, sqrt

VERSION = "class-poisson-v3"
DEFAULT_RHO = -0.05


@dataclass(slots=True)
class Strength:
    attack: float = 0.0
    weakness: float = 0.0
    weight: float = 0.0
    home: int = 0
    away: int = 0
    last: datetime | None = None
    kickoff: datetime | None = None
    previous_tier: int | None = None
    transition_season: int | None = None
    inferred: bool = False

    def at(self, when, half_life=440):
        if self.last is None:
            return self
        days = max(0, (when - self.last).total_seconds() / 86400)
        # Returning after a long absence, the old squad is less informative.
        fade = 0.5 ** (days / half_life)
        return replace(self, attack=self.attack * fade, weakness=self.weakness * fade, weight=self.weight * fade)


def bounded(rate):
    return max(0.1, min(4.0, rate))


class LeagueState:
    """Sequential log-rate model. Every observation is compared with its pre-update expectation."""

    def __init__(self):
        self.teams = {}
        self.count = 0
        self.weight = self.gf = self.ga = 0.0
        self.last = None
        self.results = [0, 0, 0]

    def _rates(self, when, neutral):
        days = (when - self.last).total_seconds() / 86400 if self.last else 0
        decay = 0.5 ** (max(0, days) / 365)
        # League level and home advantage have different amounts of evidence.
        n = self.weight * decay
        avg = ((self.gf + self.ga) * decay / 2 + 45 * 1.34) / (n + 45)
        edge = 0 if neutral else ((self.gf - self.ga) * decay / 2 + 100 * 0.145) / (n + 100)
        edge = min(0.35 * avg, max(-0.35 * avg, edge))
        return avg + edge, avg - edge, decay

    def _team(self, key, when, kickoff):
        team = self.teams.get(key)
        return team.at(when) if team else Strength()

    def _gain(self, team):
        return 0.04 + 0.08 / (1 + team.weight / 5)

    def _context(self, team, cutoff):
        return None

    def _estimate(self, home_id, away_id, when, neutral, kickoff=None):
        home = self._team(home_id, when, kickoff or when)
        away = self._team(away_id, when, kickoff or when)
        ph, pa, decay = self._rates(when, neutral)
        h = bounded(ph * exp(home.attack + away.weakness))
        a = bounded(pa * exp(away.attack + home.weakness))
        return home, away, h, a, ph, pa, decay

    def update(self, m):
        when = m.finalized_at
        if self.last and when < self.last:
            raise ValueError("results must be processed in chronological order")
        home, away, h, a, _, _, decay = self._estimate(m.home_id, m.away_id, when, m.neutral, m.kickoff)
        # Bounded innovations keep a single blowout from dominating a small sample.
        def innovation(goals, expected):
            return max(-2.5, min(3.5, goals - expected)) / sqrt(expected + 0.5)

        dh, da = innovation(m.home_goals, h), innovation(m.away_goals, a)
        # Learn relative strength faster than shared pace, which is noisier.
        pace, edge = 0.35 * (dh + da) / 2, 1.18 * (dh - da) / 2
        dh, da = pace + edge, pace - edge
        for key, team, scored, allowed, at_home in (
            (m.home_id, home, dh, da, True), (m.away_id, away, da, dh, False)
        ):
            gain = self._gain(team)
            team.attack = max(-0.85, min(0.85, team.attack + gain * scored))
            team.weakness = max(-0.85, min(0.85, team.weakness + gain * 0.85 * allowed))
            team.weight += 1
            team.home += int(at_home and not m.neutral)
            team.away += int(not at_home and not m.neutral)
            team.last = when
            team.kickoff = max(team.kickoff or m.kickoff, m.kickoff)
            self.teams[key] = team
        if not m.neutral:
            self.gf = decay * self.gf + m.home_goals
            self.ga = decay * self.ga + m.away_goals
            self.weight = decay * self.weight + 1
        else:
            self.gf *= decay
            self.ga *= decay
            self.weight *= decay
        self.last = when
        self.count += 1
        self.results[0 if m.home_goals > m.away_goals else 2 if m.home_goals < m.away_goals else 1] += 1

    def estimate(self, home_id, away_id, cutoff, neutral=False, *, kickoff=None):
        if cutoff.tzinfo is None or (self.last and self.last >= cutoff):
            raise ValueError("expected strictly earlier history and an aware cutoff")
        home, away, h, a, ph, pa, _ = self._estimate(home_id, away_id, cutoff, neutral, kickoff)
        return h, a, {
            "competition_matches": self.count, "home_venue_matches": home.home,
            "away_venue_matches": away.away, "prior_home_goals": ph, "prior_away_goals": pa,
            "calibration": "unvalidated", "model_version": VERSION,
            "quality": "limited" if min(home.weight, away.weight) < 8 or self.count < 40 else "sampled",
            "home_attack": exp(home.attack), "home_defense_conceded": exp(home.weakness),
            "away_attack": exp(away.attack), "away_defense_conceded": exp(away.weakness),
            "home_transition": self._context(home, kickoff or cutoff),
            "away_transition": self._context(away, kickoff or cutoff),
            "home_weight": home.weight, "away_weight": away.weight,
        }


@dataclass(frozen=True)
class Correction:
    """Apply one adjustment to the generating distribution, never to individual bets."""

    pace: float = 0.0
    advantage: float = 0.0
    contrast: float = 0.0
    rho: float = DEFAULT_RHO

    def __post_init__(self):
        if not (abs(self.pace) <= 0.12 and abs(self.advantage) <= 0.12
                and abs(self.contrast) <= 0.35 and -0.18 <= self.rho <= 0.05):
            raise ValueError("invalid score calibration")

    def apply(self, h, a, neutral=False):
        tilt = (0 if neutral else self.advantage) + self.contrast * log(h / a) / 2
        return bounded(h * exp(self.pace + tilt)), bounded(a * exp(self.pace - tilt))
