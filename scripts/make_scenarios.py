"""Render the synthetic supplier invoices and purchase orders used by docs/scenarios.md.

Everything here is made up: the restaurant group (Nusa Rasa Group), its suppliers,
addresses, invoice numbers and amounts. No real company or person is described.

Output (committed, so the scenario run is reproducible without this script):
  scenarios/invoices/*.png|.jpg|.pdf   what a supplier would email to AP
  scenarios/purchase_orders.json       the POs and goods receipts the ERP would hold

Run:  python scripts/make_scenarios.py
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "scenarios"
W, H = 1240, 1754  # A4 at 150 dpi

BUYER = ["Bill to: Nusa Rasa Group (central accounts payable)", "Jl. Contoh Raya No. 1, Jakarta 10000, Indonesia"]


# ---------------------------------------------------------------------------
# fonts: Arial on Windows, DejaVu on Linux, Pillow's built-in font otherwise
# ---------------------------------------------------------------------------
def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    names = ["arialbd.ttf", "DejaVuSans-Bold.ttf"] if bold else ["arial.ttf", "DejaVuSans.ttf"]
    for name in names:
        for folder in ("C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", ""):
            try:
                return ImageFont.truetype(str(Path(folder) / name) if folder else name, size)
            except OSError:
                continue
    return ImageFont.load_default(size)


# ---------------------------------------------------------------------------
# money formatting as each supplier prints it
# ---------------------------------------------------------------------------
def idr(v: float) -> str:
    return "Rp " + f"{v:,.0f}".replace(",", ".")


def sgd(v: float) -> str:
    return f"S$ {v:,.2f}"


@dataclass
class Line:
    description: str
    qty: float
    unit: str
    price: float

    @property
    def amount(self) -> float:
        return round(self.qty * self.price, 2)


@dataclass
class Invoice:
    file: str
    supplier: str
    address: str
    number: str
    date: str
    lines: list[Line]
    money: callable = idr
    tax_label: str | None = "PPN 11%"
    tax_rate: float = 0.11
    po: str | None = None
    title: str = "INVOICE"
    note: str = ""
    extra: list[str] = field(default_factory=list)

    @property
    def subtotal(self) -> float:
        return round(sum(l.amount for l in self.lines), 2)

    @property
    def tax(self) -> float:
        return round(self.subtotal * self.tax_rate, 2) if self.tax_label else 0.0

    @property
    def total(self) -> float:
        return round(self.subtotal + self.tax, 2)


# ---------------------------------------------------------------------------
# drawing
# ---------------------------------------------------------------------------
COLS = [(70, "No"), (130, "Description"), (640, "Qty"), (740, "Unit"), (850, "Unit price"), (1040, "Amount")]
RIGHT = {"Qty": 715, "Unit price": 1010, "Amount": 1170}


def _text(d: ImageDraw.ImageDraw, xy, s: str, f, right: int | None = None) -> None:
    if right is not None:
        w = d.textlength(s, font=f)
        xy = (right - w, xy[1])
    d.text(xy, s, fill=(20, 20, 20), font=f)


def _header(d: ImageDraw.ImageDraw, inv: Invoice, page: int, pages: int) -> int:
    _text(d, (70, 60), inv.supplier, font(40, True))
    _text(d, (70, 112), inv.address, font(22))
    _text(d, (70, 180), inv.title, font(56, True))
    meta = [f"{'Credit note' if inv.title != 'INVOICE' else 'Invoice'} no: {inv.number}", f"Date: {inv.date}"]
    if inv.po:
        meta.append(f"PO number: {inv.po}")
    meta += inv.extra
    y = 270
    for m in meta:
        _text(d, (70, y), m, font(26))
        y += 38
    y += 10
    for b in BUYER:
        _text(d, (70, y), b, font(22))
        y += 32
    if pages > 1:
        _text(d, (1170, 190), f"Page {page} of {pages}", font(22), right=1170)
    return y + 30


def _table_head(d: ImageDraw.ImageDraw, y: int) -> int:
    d.line((60, y - 8, 1180, y - 8), fill=(40, 40, 40), width=2)
    for x, name in COLS:
        _text(d, (x, y), name, font(24, True), right=RIGHT.get(name))
    d.line((60, y + 38, 1180, y + 38), fill=(40, 40, 40), width=2)
    return y + 56


def _row(d: ImageDraw.ImageDraw, y: int, i: int, l: Line, money) -> int:
    f = font(24)
    qty = f"{l.qty:g}"
    _text(d, (70, y), str(i), f)
    _text(d, (130, y), l.description, f)
    _text(d, (0, y), qty, f, right=RIGHT["Qty"])
    _text(d, (740, y), l.unit, f)
    _text(d, (0, y), money(l.price), f, right=RIGHT["Unit price"])
    _text(d, (0, y), money(l.amount), f, right=RIGHT["Amount"])
    return y + 44


def _totals(d: ImageDraw.ImageDraw, inv: Invoice, y: int) -> int:
    d.line((640, y, 1180, y), fill=(40, 40, 40), width=2)
    y += 18
    rows = [("Subtotal", inv.money(inv.subtotal))]
    if inv.tax_label:
        rows.append((inv.tax_label, inv.money(inv.tax)))
    elif inv.note:
        rows.append(("Tax", "exempt"))
    label = "TOTAL CREDIT" if inv.title != "INVOICE" else "TOTAL DUE"
    rows.append((label, inv.money(inv.total)))
    for k, v in rows:
        bold = k.startswith("TOTAL")
        _text(d, (700, y), k, font(28 if bold else 24, bold))
        _text(d, (0, y), v, font(28 if bold else 24, bold), right=1170)
        y += 46
    return y


def render(inv: Invoice, per_page: int = 22) -> list[Image.Image]:
    chunks = [inv.lines[i : i + per_page] for i in range(0, len(inv.lines), per_page)] or [[]]
    pages = []
    n = 1
    for p, chunk in enumerate(chunks, start=1):
        im = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(im)
        y = _table_head(d, _header(d, inv, p, len(chunks)))
        for l in chunk:
            y = _row(d, y, n, l, inv.money)
            n += 1
        if p == len(chunks):
            y = _totals(d, inv, y + 10)
            if inv.note:
                _text(d, (70, y + 30), inv.note, font(22))
            _text(
                d, (70, H - 120), "Payment: bank transfer within 30 days. Details on file with Nusa Rasa AP.", font(20)
            )
        else:
            _text(d, (70, y + 20), "Continued on next page", font(22))
        pages.append(im)
    return pages


def photograph(im: Image.Image, seed: int = 7) -> Image.Image:
    """Make a clean render look like a quick phone photo: smaller, tilted, soft,
    unevenly lit, noisy and heavily compressed."""
    rnd = random.Random(seed)
    im = im.resize((W * 3 // 5, H * 3 // 5), Image.Resampling.BILINEAR)
    im = im.rotate(2.2, expand=True, fillcolor=(120, 112, 100), resample=Image.Resampling.BICUBIC)
    im = im.filter(ImageFilter.GaussianBlur(1.1))
    im = ImageEnhance.Contrast(im).enhance(0.6)
    shade = Image.linear_gradient("L").rotate(90).resize(im.size)  # darker towards one edge
    im = Image.composite(im, ImageEnhance.Brightness(im).enhance(0.55), shade)
    px = im.load()
    for _ in range(im.width * im.height // 40):
        x, y = rnd.randrange(im.width), rnd.randrange(im.height)
        r, g, b = px[x, y]
        n = rnd.randint(-40, 40)
        px[x, y] = (max(0, min(255, r + n)), max(0, min(255, g + n)), max(0, min(255, b + n)))
    return im


# ---------------------------------------------------------------------------
# the scenario data
# ---------------------------------------------------------------------------
KGM = ("PT Kopi Gunung Mas", "Jl. Kebun Kopi No. 8, Bandung")
SPN = ("PT Segar Pangan Nusantara", "Pasar Induk Blok C-12, Jakarta Timur")
KP = ("CV Kemasan Prima", "Kawasan Industri Contoh Kav. 5, Tangerang")
BS = ("PT Bersih Selalu", "Jl. Melati No. 21, Bekasi")
SE = ("CV Sumber Es Kristal", "Jl. Pelabuhan No. 3, Jakarta Utara")
LKE = ("Lumen Kitchen Equipment Pte Ltd", "10 Example Road #05-01, Singapore 000000")
DL = ("PT Dapur Lengkap", "Jl. Niaga No. 77, Depok")

PRODUCE_NOTE = "Fresh produce is exempt from PPN."

S1_LINES = [
    Line("Arabica beans, medium roast", 20, "kg", 285000),
    Line("Robusta beans, dark roast", 10, "kg", 165000),
    Line("Drip coffee bags", 200, "pcs", 4500),
]
S2_PO = [("Chicken breast, fresh", 50, "kg", 58000), ("Shallots", 20, "kg", 40000),
         ("Red chilli", 15, "kg", 75000), ("Tomatoes", 25, "kg", 18000)]  # fmt: skip
S2_LINES = [
    Line("Chicken breast, fresh", 50, "kg", 62000),  # 6.9% over the PO price
    Line("Shallots", 20, "kg", 40400),  # exactly 1% over: inside tolerance
    Line("Red chilli", 15, "kg", 75000),
    Line("Tomatoes", 25, "kg", 18000),
]
S3_PO = [("Takeaway box 750 ml", 500, "pcs", 1800), ("Paper cup 12 oz", 1000, "pcs", 950)]
S4_LINES = [
    Line("Floor cleaner 5 L", 12, "jerry", 85000),
    Line("Dish soap 5 L", 10, "jerry", 62000),
    Line("Trash bags, large (roll)", 40, "roll", 23500),
]
S4B_LINES = [Line("Ice block 25 kg", 60, "block", 32000), Line("Crushed ice 10 kg", 80, "bag", 18000)]
S5_LINES = [
    Line("Combi oven service kit", 1, "set", 1850.00),
    Line("Door gasket set", 4, "set", 162.50),
    Line("Core temperature probe", 2, "pcs", 1000.00),
]
S6_LINES = [
    Line("Carrots", 30, "kg", 16000),
    Line("Cabbage", 20, "kg", 12000),
    Line("Spring onion", 8, "kg", 35000),
    Line("Garlic, peeled", 10, "kg", 52000),
]
S8_ITEMS = [
    ("Nitrile gloves M (box 100)", 30, "box", 68000), ("Nitrile gloves L (box 100)", 30, "box", 68000),
    ("Hair net (pack 100)", 10, "pack", 45000), ("Aluminium foil 30 cm", 24, "roll", 52000),
    ("Cling wrap 45 cm", 24, "roll", 61000), ("Baking paper 40 cm", 12, "roll", 48000),
    ("Piping bag disposable", 10, "pack", 39000), ("Kitchen towel roll", 48, "roll", 14500),
    ("Paper napkin (pack 250)", 60, "pack", 21000), ("Wooden chopsticks (pack 100)", 40, "pack", 17500),
    ("Bamboo skewer 25 cm", 20, "pack", 12000), ("Plastic spoon (pack 100)", 30, "pack", 15500),
    ("Plastic fork (pack 100)", 30, "pack", 15500), ("Sauce cup 2 oz (pack 100)", 25, "pack", 19000),
    ("Food label sticker (roll)", 15, "roll", 27000), ("Vacuum bag 20x30 (pack 100)", 10, "pack", 88000),
    ("Cutting board blue", 6, "pcs", 95000), ("Cutting board red", 6, "pcs", 95000),
    ("Stainless ladle", 8, "pcs", 42000), ("Silicone spatula", 12, "pcs", 36000),
    ("Measuring jug 1 L", 6, "pcs", 33000), ("Food container 2 L", 24, "pcs", 29000),
    ("Food container 5 L", 12, "pcs", 47000), ("Gastronorm pan 1/3", 10, "pcs", 118000),
    ("Thermometer probe covers", 5, "pack", 54000), ("Dishwasher rinse aid 5 L", 4, "jerry", 145000),
]  # fmt: skip


def po(number, supplier, lines, received=None, currency="IDR", gr=True):
    lines = [{"description": d, "quantity": q, "unit_price": p} for d, q, _u, p in lines]
    rec = received or [l["quantity"] for l in lines]
    return {
        "po_number": number,
        "vendor": supplier,
        "currency": currency,
        "lines": lines,
        "gr_number": number.replace("PO", "GR") if gr else None,
        "gr_lines": [{"description": l["description"], "received_qty": r} for l, r in zip(lines, rec, strict=True)]
        if gr
        else [],
    }


def line_rows(lines: list[Line]) -> list[tuple]:
    return [(l.description, l.qty, l.unit, l.price) for l in lines]


def build() -> tuple[list[tuple[Invoice, str]], list[dict]]:
    pos = [
        po("PO-NR-2026-0101", KGM[0], line_rows(S1_LINES)),
        po("PO-NR-2026-0102", SPN[0], S2_PO),
        po("PO-NR-2026-0103", KP[0], S3_PO, received=[300, 1000]),  # only 300 boxes arrived
        po("PO-NR-2026-0104", BS[0], line_rows(S4_LINES)),
        po("PO-NR-2026-0105", SE[0], line_rows(S4B_LINES)),
        po("PO-NR-2026-0106", LKE[0], line_rows(S5_LINES), currency="SGD"),
        po("PO-NR-2026-0107", SPN[0], line_rows(S6_LINES)),
        po("PO-NR-2026-0108", DL[0], S8_ITEMS),
    ]
    produce = {"tax_label": None, "tax_rate": 0.0, "note": PRODUCE_NOTE}
    s3_box = S3_PO[0][:3]
    invs = [
        (Invoice("s1-kopi-clean.png", *KGM, "INV/KGM/2026/0457", "02 Dec 2026", S1_LINES, po="PO-NR-2026-0101"), "png"),
        (
            Invoice(
                "s2-segar-price.png",
                *SPN,
                "INV/SPN/2026/1187",
                "03 Dec 2026",
                S2_LINES,
                po="PO-NR-2026-0102",
                **produce,
            ),
            "png",
        ),  # fmt: skip
        (
            Invoice(
                "s3a-kemasan-partial.png",
                *KP,
                "INV-KP-26-0388",
                "04 Dec 2026",
                [Line(*s3_box, 1800), Line("Paper cup 12 oz", 1000, "pcs", 950)],
                po="PO-NR-2026-0103",
            ),
            "png",
        ),  # fmt: skip
        (
            Invoice(
                "s3b-kemasan-corrected.png",
                *KP,
                "INV-KP-26-0388R",
                "08 Dec 2026",
                [Line(s3_box[0], 300, "pcs", 1800), Line("Paper cup 12 oz", 1000, "pcs", 950)],
                po="PO-NR-2026-0103",
                extra=["Replaces invoice INV-KP-26-0388"],
            ),
            "png",
        ),  # fmt: skip
        (
            Invoice(
                "s3c-kemasan-rest.png",
                *KP,
                "INV-KP-26-0402",
                "15 Dec 2026",
                [Line(s3_box[0], 200, "pcs", 1800)],
                po="PO-NR-2026-0103",
            ),
            "png",
        ),  # fmt: skip
        (Invoice("s4a-bersih.png", *BS, "INV-0912", "02 Dec 2026", S4_LINES, po="PO-NR-2026-0104"), "png"),
        (Invoice("s4b-bersih-resent.png", *BS, "INV-0927", "16 Dec 2026", S4_LINES, po="PO-NR-2026-0104"), "png"),
        (Invoice("s4c-sumber-es.png", *SE, "INV-0912", "05 Dec 2026", S4B_LINES, po="PO-NR-2026-0105"), "png"),
        (
            Invoice(
                "s5-lumen-sgd.png",
                *LKE,
                "LKE-24811",
                "06 Dec 2026",
                S5_LINES,
                money=sgd,
                tax_label="GST 9%",
                tax_rate=0.09,
                po="PO-NR-2026-0106",
                extra=["Deliver to: Nusa Rasa Singapore outlet"],
            ),
            "png",
        ),  # fmt: skip
        (
            Invoice(
                "s6-segar-photo.jpg",
                *SPN,
                "INV/SPN/2026/1203",
                "09 Dec 2026",
                S6_LINES,
                po="PO-NR-2026-0107",
                **produce,
            ),
            "photo",
        ),  # fmt: skip
        (
            Invoice(
                "s7-segar-credit.png",
                *SPN,
                "CN/SPN/2026/0031",
                "10 Dec 2026",
                [Line("Price correction: chicken breast (INV/SPN/2026/1187)", 50, "kg", 4000)],
                title="CREDIT NOTE",
                extra=["Against invoice: INV/SPN/2026/1187"],
                **produce,
            ),
            "png",
        ),  # fmt: skip
        (
            Invoice("s8-dapur-multipage.pdf", *DL, "DL/INV/2026/3310", "12 Dec 2026", [Line(*i) for i in S8_ITEMS]),
            "pdf",
        ),  # fmt: skip
    ]
    return invs, pos


def main() -> None:
    (OUT / "invoices").mkdir(parents=True, exist_ok=True)
    invs, pos = build()
    for inv, kind in invs:
        path = OUT / "invoices" / inv.file
        pages = render(inv)
        if kind == "pdf":
            pages[0].save(path, save_all=True, append_images=pages[1:], resolution=150)
        elif kind == "photo":
            photograph(pages[0]).save(path, quality=38)
        else:
            pages[0].save(path, optimize=True)
        print(f"{path.relative_to(ROOT)}  total {inv.money(inv.total)}  ({len(pages)} page(s))")
    (OUT / "purchase_orders.json").write_text(json.dumps(pos, indent=1), "utf-8")
    print(f"scenarios/purchase_orders.json  {len(pos)} POs")


if __name__ == "__main__":
    main()
