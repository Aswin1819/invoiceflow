"""Turning receipt text like "Rp 1.591.600", "25,000" or "x2" into numbers.

This looks trivial and is where a lot of real AP automation bugs live: the same
string "25.000" means twenty-five thousand in Indonesia and twenty-five in the US.
CORD receipts are Indonesian, so a separator followed by exactly three digits is
treated as a thousands separator, except for the currencies priced in thousandths
(Kuwaiti dinar and friends), where "KWD 1.250" is one dinar and 250 fils.
"""

from __future__ import annotations

import math
import re

_NUM = re.compile(r"-?\d[\d.,]*")

# ISO 4217 currencies with three decimal places (1 dinar = 1000 fils / millimes).
THREE_DECIMAL = {"BHD", "JOD", "KWD", "LYD", "OMR", "TND"}
ZERO_DECIMAL = {"IDR", "JPY", "KRW", "VND"}


def decimals(currency: str | None) -> int:
    """Decimal places the currency is priced in: 0 (rupiah, yen), 3 (dinar), else 2."""
    cur = (currency or "").upper()
    return 0 if cur in ZERO_DECIMAL else 3 if cur in THREE_DECIMAL else 2


def parse_amount(text: str | int | float | None, currency: str | None = None) -> float | None:
    """Return the first number in `text`, or None.

    >>> parse_amount("Rp 1.591.600")
    1591600.0
    >>> parse_amount("25,000.50")
    25000.5
    >>> parse_amount("12,5")
    12.5
    >>> parse_amount("KWD 1.250", "KWD")
    1.25
    >>> parse_amount("1,250.500", "KWD")
    1250.5
    """
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text) if math.isfinite(text) else None
    m = _NUM.search(str(text).replace(" ", ""))
    if not m:
        return None
    s = m.group(0).rstrip(".,")
    neg = s.startswith("-")
    s = s.lstrip("-")
    if not s:
        return None
    seps = [i for i, c in enumerate(s) if c in ".,"]
    if not seps:
        val = float(s)
    else:
        last = seps[-1]
        tail = len(s) - last - 1
        # In a three-decimal currency, a last separator that differs from the ones
        # before it (or stands alone) is the decimal point, even with three digits after.
        lone = len(seps) == 1 or s[last] != s[seps[-2]]
        if decimals(currency) == 3 and tail == 3 and lone:
            whole = re.sub(r"[.,]", "", s[:last])
            val = float(f"{whole or 0}.{s[last + 1 :]}")
        elif tail == 3 or (len(seps) > 1 and s[last] == s[seps[-2]]):
            # every separator is a thousands separator: "1.591.600", "25,000"
            val = float(re.sub(r"[.,]", "", s))
        else:
            # last separator is the decimal point: "25,000.50", "12,5"
            whole = re.sub(r"[.,]", "", s[:last])
            val = float(f"{whole or 0}.{s[last + 1 :]}")
    if not math.isfinite(val):
        return None
    return -val if neg else val


def parse_quantity(text: str | int | float | None) -> float | None:
    """Quantities appear as "2", "x2", "2x", "2.00", "1 PCS"."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text) if math.isfinite(text) else None
    m = re.search(r"\d+(?:[.,]\d+)?", str(text))
    if not m:
        return None
    return float(m.group(0).replace(",", "."))


def fmt(value: float | None, currency: str | None = None) -> str | None:
    """Canonical string form used for field values and comparisons: '45500', '12.5' or
    '1.255' (a dinar amount keeps its fils). Rounded to the currency's decimals; with no
    currency, to at most three, so nothing priced in thousandths is cut."""
    if value is None:
        return None
    places = decimals(currency) if currency else 3
    value = round(float(value), places)
    return str(int(value)) if value.is_integer() else f"{value:.{places}f}".rstrip("0").rstrip(".")


def close(a: float | None, b: float | None, rel: float = 0.01, abs_: float = 1.0) -> bool:
    if a is None or b is None:
        return False
    return abs(a - b) <= max(abs_, rel * max(abs(a), abs(b)))


# --- currency-aware tolerances ------------------------------------------------
# The smallest unit each currency is priced in. Rupiah and yen have no cents.
MINOR_UNIT = {"IDR": 1.0, "JPY": 1.0, "KRW": 1.0, "VND": 1.0, **{c: 0.001 for c in THREE_DECIMAL}}
# How far printed totals may drift from the sum of their parts through rounding:
# rupiah totals are often rounded to the nearest 100, cent currencies by a few cents.
ROUNDING_SLACK = {"IDR": 100.0, "JPY": 1.0, "KRW": 10.0, "VND": 100.0, **{c: 0.005 for c in THREE_DECIMAL}}
ARITH_REL = 0.001  # 0.1%: the most rounding seen on the 100 CORD receipts is 0.03%


def minor_unit(currency: str | None) -> float:
    return MINOR_UNIT.get((currency or "").upper(), 0.01)


def adds_up(a: float | None, b: float | None, currency: str | None = None) -> bool:
    """Do two amounts agree up to rounding? Used for "lines sum to the subtotal" and
    "subtotal + tax = total". Deliberately tight: 1% of a large invoice is real money."""
    if a is None or b is None:
        return False
    slack = ROUNDING_SLACK.get((currency or "").upper(), 0.05)
    return abs(a - b) <= max(slack, ARITH_REL * max(abs(a), abs(b))) + 1e-9


def within_tolerance(invoiced: float, agreed: float, rel: float, currency: str | None = None) -> bool:
    """Is an invoiced unit price within `rel` of the agreed (PO) price? The tolerance
    is a share of the *PO* price, and a difference of exactly the limit passes.
    One minor unit of slack absorbs printing to the cent (or rupiah)."""
    limit = max(rel * abs(agreed), minor_unit(currency))
    return round(abs(invoiced - agreed), 6) <= round(limit, 6)
