"""The OCR layer: a document = an image + a list of positioned text tokens.

Why there is no OCR engine here: CORD ships professionally verified OCR words with
4-point boxes for every receipt. Using them (a) keeps the evaluation about
*extraction*, not about which OCR engine we installed, and (b) needs no native
binary on Windows. The `OcrProvider` protocol is the seam where a real engine
(Textract, Azure Document Intelligence, Tesseract) plugs in for unseen documents.

Each token gets a stable integer id. The LLM cites token ids; we turn ids back
into a bounding box. That is how every extracted value links to a region of the page.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass
class Token:
    id: int
    text: str
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1 in image pixels
    line: int  # tokens on the same printed row share a line number
    page: int = 1


@dataclass
class OcrDocument:
    width: int
    height: int
    tokens: list[Token] = field(default_factory=list)
    engine: str = "none"

    def lines(self) -> list[list[Token]]:
        """Tokens grouped by printed row, top to bottom, left to right."""
        by_line: dict[int, list[Token]] = {}
        for t in self.tokens:
            by_line.setdefault(t.line, []).append(t)
        rows = [sorted(ts, key=lambda t: t.bbox[0]) for ts in by_line.values()]
        return sorted(rows, key=lambda ts: min(t.bbox[1] for t in ts))

    def region(self, token_ids: list[int]) -> dict | None:
        """Union bbox + text of the cited tokens; the 'citation' stored on a field."""
        cited = [t for t in self.tokens if t.id in set(token_ids)]
        if not cited:
            return None
        return {
            "page": cited[0].page,
            "bbox": [
                min(t.bbox[0] for t in cited),
                min(t.bbox[1] for t in cited),
                max(t.bbox[2] for t in cited),
                max(t.bbox[3] for t in cited),
            ],
            "text": " ".join(t.text for t in sorted(cited, key=lambda t: (t.line, t.bbox[0]))),
        }


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tokens_from_cord(doc: dict) -> OcrDocument:
    """Convert a doc written by scripts/fetch_data.py.

    The CORD `category` label on each token is ground truth and is deliberately
    dropped here: neither the model nor the baseline may see it.
    """
    # CORD row_id is per-line; fall back to y-position buckets if missing.
    tokens = []
    for i, t in enumerate(doc["tokens"]):
        line = t.get("row_id")
        if line is None:
            line = int(t["bbox"][1] // 12)
        tokens.append(Token(id=i, text=t["text"], bbox=tuple(t["bbox"]), line=int(line)))
    return OcrDocument(width=doc["width"], height=doc["height"], tokens=tokens, engine="cord-provided")


class OcrProvider(Protocol):
    def ocr(self, image_bytes: bytes, sha256: str) -> OcrDocument | None: ...


class CordOcrProvider:
    """Looks an uploaded image up by content hash among the CORD receipts.

    Uploading one of the dataset images (or ingesting a sample) gets its real OCR.
    Any other image returns None and the pipeline falls back to vision-only
    extraction (Claude reads the image; no token citations).
    """

    def __init__(self, cord_dir: Path):
        self.cord_dir = cord_dir
        self._by_hash: dict[str, str] | None = None

    def _index(self) -> dict[str, str]:
        if self._by_hash is None:
            self._by_hash = {}
            img_dir = self.cord_dir / "images"
            if img_dir.exists():
                for p in sorted(img_dir.glob("*.png")):
                    self._by_hash[sha256_bytes(p.read_bytes())] = p.stem
        return self._by_hash

    def doc_id_for(self, sha256: str) -> str | None:
        return self._index().get(sha256)

    def load(self, doc_id: str) -> dict:
        return json.loads((self.cord_dir / "docs" / f"{doc_id}.json").read_text("utf-8"))

    def ocr(self, image_bytes: bytes, sha256: str) -> OcrDocument | None:
        doc_id = self.doc_id_for(sha256)
        return tokens_from_cord(self.load(doc_id)) if doc_id else None
