"""Expand English monetary amounts and percentages for speech synthesis."""
import re


_SMALL = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
          "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
          "eighteen", "nineteen")
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_SCALES = ("", "thousand", "million", "billion", "trillion")
_INTEGER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)"
_AMOUNT = rf"(?:{_INTEGER}(?:\.[0-9]+)?|\.[0-9]+)"
_MARKED_NUMBER = re.compile(
    rf"(?P<literal>(?:https?://|www\.)\S+|`[^`\n]*`)"
    rf"|(?<![\w.,$%+\-−*/=])(?P<sign>[+\-−]?)(?:\$(?P<dollars>{_AMOUNT})|(?P<percent>{_AMOUNT})[ \t]*%)"
    rf"(?![\w$%+\-−*/=]|[.,][0-9])",
    re.IGNORECASE,
)


def _small_number(value: int) -> str:
    if value < 20:
        return _SMALL[value]
    if value < 100:
        tens, units = divmod(value, 10)
        return f"{_TENS[tens]}-{_SMALL[units]}" if units else _TENS[tens]
    hundreds, remainder = divmod(value, 100)
    words = f"{_SMALL[hundreds]} hundred"
    return f"{words} {_small_number(remainder)}" if remainder else words


def _whole_number(value: int) -> str:
    if not value:
        return "zero"
    groups = []
    for scale in _SCALES:
        value, group = divmod(value, 1000)
        if group:
            groups.append(f"{_small_number(group)} {scale}".rstrip())
        if not value:
            break
    return " ".join(reversed(groups))


def _expand(match: re.Match) -> str:
    if match["literal"]:
        return match[0]
    amount = match["dollars"] or match["percent"]
    whole, _, fraction = amount.replace(",", "").partition(".")
    if len(whole) > 3 * len(_SCALES) or len(fraction) > (2 if match["dollars"] else 12):
        return match[0]
    count = int(whole or "0")
    words = _whole_number(count)
    sign = {"-": "minus ", "−": "minus ", "+": "plus "}.get(match["sign"], "")
    if match["percent"]:
        if fraction:
            words += " point " + " ".join(_SMALL[int(digit)] for digit in fraction)
        return f"{sign}{words} percent"
    cents = int(fraction.ljust(2, "0"))
    dollars = f"{words} dollar{'s' if count != 1 else ''}"
    if not cents:
        return sign + dollars
    cents_words = f"{_small_number(cents)} cent{'s' if cents != 1 else ''}"
    return sign + (f"{dollars} and {cents_words}" if count else cents_words)


def expand_english_numbers(text: str) -> str:
    return _MARKED_NUMBER.sub(_expand, text)
