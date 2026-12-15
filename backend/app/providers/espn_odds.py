"""Read quoted prices and their exact lines from the ESPN scoreboard payload."""
import re


def decimal_price(value):
    integer = str(value).strip().replace("−", "-")
    if not re.fullmatch(r"[+-]?\d{3,5}(?:\.0+)?", integer):
        return None
    price = int(integer.split(".")[0])
    if not 100 <= abs(price) <= 10000:
        return None
    return round(1 + (100 / -price if price < 0 else price / 100), 4)


def object_at(obj, key):
    value = obj.get(key)
    return value if isinstance(value, dict) else {}


def closing_quote(obj, market, side):
    return object_at(object_at(object_at(obj, market), side), "close")


def prematch_odds(items):
    if not isinstance(items, list):
        return None
    for item in items:
        if not isinstance(item, dict):
            continue
        source = object_at(item, "provider")
        name = source.get("name") or source.get("displayName")
        if not isinstance(name, str) or not name.strip():
            continue
        prices = {}
        for side, key in (("home", "P1"), ("draw", "X"), ("away", "P2")):
            price = decimal_price(closing_quote(item, "moneyline", side).get("odds"))
            legacy = object_at(item, f"{side}TeamOdds" if side != "draw" else "drawOdds")
            price = price or decimal_price(legacy.get("moneyLine"))
            if price:
                prices[key] = price
        for side, prefix in (("over", "o"), ("under", "u")):
            quote = closing_quote(item, "total", side)
            line = str(quote.get("line", "")).strip()
            price = decimal_price(quote.get("odds"))
            if price and re.fullmatch(prefix + r"[0-9]+\.5", line, re.I):
                prices[f"total_{side}:{float(line[1:]):g}"] = price
        for side, equivalent in (("home", "1X"), ("away", "X2")):
            quote = closing_quote(item, "pointSpread", side)
            line = str(quote.get("line", "")).strip()
            price = decimal_price(quote.get("odds"))
            if price and re.fullmatch(r"[+-]?[0-9]+(?:\.5|\.0)?", line):
                number = float(line)
                key = equivalent if number == 0.5 else f"{side}_handicap:{number:g}"
                prices[key] = price
        if prices:
            return {"provider": name[:80], "prices": prices}
    return None
