"""The supplier master: who we buy from, under every name they print.

A supplier signs its invoices "PT Kopi Gunung Mas", "Kopi Gunung Mas" or "KGM Coffee";
the PO says "PT. KOPI GUNUNG MAS TBK". Comparing raw strings would flag all of those,
and missing a real mismatch (an invoice from one company against another company's
PO) is how invoice fraud gets paid. So names are compared in two steps:

1. Normalise: case, accents, punctuation and legal forms (PT, Tbk, Ltd, Inc, GmbH,
   W.L.L. ...) are dropped, and the remaining words are joined without spaces, so OCR
   that lost a space ("PT DapurLengkap") still lands on the same key.
2. Look the key up in the supplier master, where each supplier lists its aliases
   (trading names, old names, abbreviations). Two names are the same supplier when
   they resolve to the same entry, or, for suppliers not in the master yet, when the
   keys are equal or differ only by OCR noise.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from .matching import similarity
from .models import Supplier

# Legal forms in the countries this team buys from, and the common ones elsewhere.
LEGAL_FORMS = {
    # Indonesia, Malaysia, Singapore
    "pt", "cv", "tbk", "persero", "ud", "pte", "sdn", "bhd", "berhad",
    # English-speaking
    "ltd", "limited", "inc", "incorporated", "llc", "llp", "lp", "plc", "co", "company", "corp", "corporation",
    # Europe
    "gmbh", "ag", "kg", "ohg", "bv", "nv", "sa", "sas", "sarl", "srl", "spa", "ab", "as", "oy",
    # Gulf
    "wll", "ksc", "kscc", "spc", "fze", "fzco",
}  # fmt: skip
NOISE_RATIO = 0.9  # keys this similar differ by OCR noise (one or two characters)


def name_key(name: str | None) -> str:
    """'PT. Kopi Gunung Mas Tbk' -> 'kopigunungmas'. Empty when nothing is left."""
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = s.replace("&", " and ")
    s = re.sub(r"\b(?:[a-z]\.){2,}", lambda m: m.group(0).replace(".", ""), s)  # "w.l.l." -> "wll"
    words = [w for w in re.findall(r"[a-z0-9]+", s) if w not in LEGAL_FORMS]
    return "".join(words)


def _index(session: Session) -> dict[str, str]:
    """name key -> supplier code, for every name and alias in the master."""
    out: dict[str, str] = {}
    for sup in session.scalars(select(Supplier)).all():
        for n in [sup.name, *(sup.aliases or [])]:
            if k := name_key(n):
                out[k] = sup.code
    return out


def resolve(session: Session, name: str | None) -> str | None:
    """The supplier code a printed name belongs to, or None if the master does not know it."""
    return _index(session).get(name_key(name)) if name else None


def vendor_check(session: Session, invoice_supplier: str | None, po_vendor: str | None) -> dict | None:
    """Is the invoice from the supplier the PO was placed with?

    Returns None when either name is missing (nothing to compare), otherwise
    {"status": "same" | "alias" | "mismatch", "invoice": ..., "po": ..., "code": ...}."""
    if not invoice_supplier or not po_vendor:
        return None
    index = _index(session)
    ki, kp = name_key(invoice_supplier), name_key(po_vendor)
    ci, cp = index.get(ki), index.get(kp)
    out = {"invoice": invoice_supplier, "po": po_vendor, "code": cp or ci}
    if ci and cp:
        status = ("same" if ki == kp else "alias") if ci == cp else "mismatch"
    elif ki and ki == kp:
        status = "same"
    elif ki and kp and SequenceMatcher(None, ki, kp).ratio() >= NOISE_RATIO:
        status = "same"  # one or two characters apart: an OCR slip, not another company
    else:
        status = "mismatch"
    return {**out, "status": status}


def same_supplier(session: Session | None, a: str | None, b: str | None) -> bool | None:
    """For the duplicate check: True/False when both names are known, None otherwise.
    Looser than vendor_check on purpose: when unsure, treat two invoices as possibly
    from the same supplier, so a re-sent bill is held rather than paid twice."""
    if not a or not b:
        return None
    if session is not None:
        index = _index(session)
        ca, cb = index.get(name_key(a)), index.get(name_key(b))
        if ca and cb:
            return ca == cb
    strip = lambda s: " ".join(w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in LEGAL_FORMS)  # noqa: E731
    return name_key(a) == name_key(b) or similarity(strip(a), strip(b)) >= 0.5
