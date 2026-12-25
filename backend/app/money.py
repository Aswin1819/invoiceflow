"""Turning receipt text like "Rp 1.591.600", "25,000" or "x2" into numbers.

This looks trivial and is where a lot of real AP automation bugs live: the same
string "25.000" means twenty-five thousand in Indonesia and twenty-five in the US.
CORD receipts are Indonesian, so a separator followed by exactly three digits is
treated as a thousands separator.
"""

from __future__ import annotations

import math
import re

_NUM = re.compile(r"-?\d[\d.,]*")


def parse_amount(text: str | int | float | None) -> float | None:
    """Return the first number in `text`, or None.

    >>> parse_amount("Rp 1.591.600")
    1591600.0
    >>> parse_amount("25,000.50")
    25000.5
    >>> parse_amount("12,5")
    12.5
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
        if tail == 3 or (len(seps) > 1 and s[last] == s[seps[-2]]):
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


def fmt(value: float | None) -> str | None:
    """Canonical string form used for field values and comparisons: '45500' or '12.5'."""
    if value is None:
        return None
    return str(int(value)) if float(value).is_integer() else f"{value:.2f}".rstrip("0").rstrip(".")


def close(a: float | None, b: float | None, rel: float = 0.01, abs_: float = 1.0) -> bool:
    if a is None or b is None:
        return False
    return abs(a - b) <= max(abs_, rel * max(abs(a), abs(b)))
