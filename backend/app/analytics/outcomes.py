"""Win, void and loss for one full-time market, shared by evaluation and settlement."""
from math import floor, isfinite


def asian_result(margin: int, line: float) -> str:
    """Classify a full game result with an integer, half or split-quarter line."""
    if not isfinite(line) or line * 4 != int(line * 4):
        raise ValueError("Asian lines must be in quarter-goal steps")
    lower = floor(line*2)/2
    upper = lower if line == lower else lower + .5
    a, b = margin + lower, margin + upper
    if a > 0:
        return "won"
    if b < 0:
        return "lost"
    if a < 0:
        return "half_lost"
    if b > 0:
        return "half_won"
    return "pushed"


def settlement(key: str, home: int, away: int) -> str:
    code, _, value = key.partition(":")
    line = float(value) if value else None
    if code == "P1":
        margin = home - away - 0.5
    elif code == "P2":
        margin = away - home - 0.5
    elif code == "1X":
        margin = home - away + 0.5
    elif code == "X2":
        margin = away - home + 0.5
    elif code in {"home_handicap", "away_handicap"}:
        margin = (home - away if code == "home_handicap" else away - home) + line
    else:
        side, _, direction = code.partition("_")
        if side not in {"total", "home", "away"} or direction not in {"over", "under"}:
            raise ValueError("unknown market")
        goals = {"total": home + away, "home": home, "away": away}[side]
        margin = goals - line if direction == "over" else line - goals
    return "won" if margin > 0 else "pushed" if margin == 0 else "lost"
