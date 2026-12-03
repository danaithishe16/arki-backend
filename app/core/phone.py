"""Ethiopian phone numbers in one format, so the same number typed two ways is recognised as one.

Stored format is E.164: `+2519XXXXXXXX` (mobile) or `+2511XXXXXXXX` (landline, e.g. Addis 011).
Accepted input: `0911223344`, `911223344`, `251911223344`, `+251 91 122 3344`, `+251-911-223344`.
Foreign numbers that already start with `+` are kept (spaces and dashes removed).
"""

import re

_SEPARATORS = re.compile(r"[\s\-().]")
_E164 = re.compile(r"^\+[1-9][0-9]{7,14}$")


def normalize_phone(value: str) -> str | None:
    """Return the number as `+251...` (or another `+country...`), or None if it is not a phone number."""
    digits = _SEPARATORS.sub("", value or "")
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if digits.startswith("+"):
        return digits if _E164.match(digits) else None
    if not digits.isdigit():
        return None
    if digits.startswith("251") and len(digits) == 12:
        return "+" + digits
    if digits.startswith("0") and len(digits) == 10:
        return "+251" + digits[1:]
    if len(digits) == 9 and digits[0] in "179":  # 9xx / 7xx mobile, 1x landline without the leading 0
        return "+251" + digits
    return None
