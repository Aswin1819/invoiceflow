"""The OCR layer: a document = an image + a list of positioned text tokens.

Two sources, tried in order (`OcrService`):
  1. CORD lookup  – the dataset ships professionally verified OCR words with boxes
                    for every receipt. Using them keeps the evaluation about
                    *extraction*, not about which OCR engine we installed.
  2. Local engine – RapidOCR (ONNX models in a pip wheel, no native install, runs on
                    CPU) for everything else: a supplier's PDF, a phone photo. Without
                    it, any document outside the dataset reached Claude with no text
                    and the default Claude Code provider could not read it at all.
A managed service (Textract, Azure Document Intelligence) would plug in at the
same `OcrProvider` seam.

Each token gets a stable integer id. The LLM cites token ids; we turn ids back
into a bounding box. That is how every extracted value links to a region of the page.
"""

from __future__ import annotations

import hashlib
import json
import statistics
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


class RapidOcrEngine:
    """Local OCR with RapidOCR. One token per detected text box (a word or a short
    phrase); boxes whose vertical centres line up share a printed line."""

    engine = "rapidocr"

    def __init__(self) -> None:
        from rapidocr_onnxruntime import RapidOCR  # optional dependency, imported lazily

        self._ocr = RapidOCR()

    def ocr(self, image_bytes: bytes, sha256: str = "") -> OcrDocument | None:
        import io

        import numpy as np
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as im:
            rgb = im.convert("RGB")
        result, _ = self._ocr(np.asarray(rgb)[:, :, ::-1])  # the engine expects BGR
        boxes, slopes = [], []
        for quad, text, score in result or []:
            xs, ys = [p[0] for p in quad], [p[1] for p in quad]
            if str(text).strip() and float(score) >= 0.3:
                boxes.append(((min(xs), min(ys), max(xs), max(ys)), str(text).strip()))
                (x0, y0), (x1, y1) = quad[0], quad[1]  # top-left, top-right corners
                if x1 - x0 > 2 * (max(ys) - min(ys)):  # only wide boxes give a reliable angle
                    slopes.append((y1 - y0) / (x1 - x0))
        slope = statistics.median(slopes) if slopes else 0.0
        tokens = group_lines(boxes, slope)
        return OcrDocument(width=rgb.width, height=rgb.height, tokens=tokens, engine=self.engine)


def group_lines(boxes: list[tuple[tuple[float, float, float, float], str]], slope: float = 0.0) -> list[Token]:
    """Assign line numbers: a box joins a line when its vertical centre lies within
    half a box height of that line's centre. Ids follow reading order.

    `slope` is the page tilt (rise per pixel, from the OCR's rotated boxes). On a tilted
    photo a description on the left sits higher or lower than its amount on the right, so
    centres are first moved back to where they would be on a straight page."""
    lines: list[list] = []  # [centre_y, height, [(bbox, text)]]

    def straightened(bbox: tuple[float, float, float, float]) -> tuple[float, float]:
        cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
        h = max(1.0, (bbox[3] - bbox[1]) - abs(slope) * (bbox[2] - bbox[0]))
        return cy - slope * cx, h

    for bbox, text in sorted(boxes, key=lambda b: straightened(b[0])[0]):
        cy, h = straightened(bbox)
        row = next((r for r in lines if abs(r[0] - cy) <= max(r[1], h) / 2), None)
        if row is None:
            lines.append([cy, h, [(bbox, text)]])
        else:
            row[2].append((bbox, text))
    tokens: list[Token] = []
    for n, (_cy, _h, items) in enumerate(lines):
        for bbox, text in sorted(items, key=lambda b: b[0][0]):
            tokens.append(Token(id=len(tokens), text=text, bbox=tuple(float(v) for v in bbox), line=n))
    return tokens


def make_local_engine(choice: str) -> RapidOcrEngine | None:
    """'auto' = RapidOCR if installed, 'rapidocr' = required, 'none' = off."""
    if choice == "none":
        return None
    try:
        return RapidOcrEngine()
    except ImportError:
        if choice == "rapidocr":
            raise
        return None


class OcrService:
    """CORD lookup first, then the local engine (if any)."""

    def __init__(self, cord_dir: Path, engine: str = "auto"):
        self.cord = CordOcrProvider(cord_dir)
        self._choice = engine
        self._local: RapidOcrEngine | None = None
        self._loaded = False

    @property
    def local(self) -> RapidOcrEngine | None:
        if not self._loaded:  # model load takes a second: only when first needed
            self._local, self._loaded = make_local_engine(self._choice), True
        return self._local

    def doc_id_for(self, sha256: str) -> str | None:
        return self.cord.doc_id_for(sha256)

    def ocr(self, image_bytes: bytes, sha256: str) -> OcrDocument | None:
        doc = self.cord.ocr(image_bytes, sha256)
        if doc is None and self.local is not None:
            doc = self.local.ocr(image_bytes, sha256)
        return doc


class CordOcrProvider:
    """Looks an uploaded image up by content hash among the CORD receipts.

    Uploading one of the dataset images (or ingesting a sample) gets its real OCR.
    Any other image returns None here; `OcrService` then tries the local engine.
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
