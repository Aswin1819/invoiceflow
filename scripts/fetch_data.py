"""Download the real CORD-v2 receipt dataset (test split) and unpack it.

CORD-v2 (Clova AI, CC-BY-4.0) contains photographed Indonesian shop receipts with:
  * the receipt image,
  * OCR words with 4-point bounding boxes ("valid_line" -> "words" -> "quad"),
  * a structured ground-truth parse (menu items, subtotal, tax, total ...).

We only need the 100-document *test* split: it is small enough to commit to memory
and it is the split nobody trains on, so it is fair to evaluate against.

Output layout (all git-ignored under data/raw/):
  data/raw/cord-v2-test.parquet          the original file, untouched
  data/raw/cord/images/<doc_id>.png      one image per receipt
  data/raw/cord/docs/<doc_id>.json       OCR tokens + ground truth, our normalised shape

Run:  python scripts/fetch_data.py            (idempotent; skips finished steps)
"""

from __future__ import annotations

import io
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PARQUET = RAW / "cord-v2-test.parquet"
OUT = RAW / "cord"
URL = (
    "https://huggingface.co/datasets/naver-clova-ix/cord-v2/resolve/main/"
    "data/test-00000-of-00001-9c204eb3f4e11791.parquet"
)
EXPECTED_ROWS = 100


def download() -> None:
    if PARQUET.exists() and PARQUET.stat().st_size > 1_000_000:
        print(f"[skip] {PARQUET.name} already present ({PARQUET.stat().st_size:,} bytes)")
        return
    RAW.mkdir(parents=True, exist_ok=True)
    tmp = PARQUET.with_suffix(".part")
    print(f"[get ] {URL}")
    with urllib.request.urlopen(URL, timeout=60) as resp, open(tmp, "wb") as fh:
        total = int(resp.headers.get("Content-Length", 0))
        done = 0
        while chunk := resp.read(1 << 20):
            fh.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r       {done / total:6.1%} of {total:,} bytes", end="", flush=True)
    print()
    tmp.replace(PARQUET)


def unpack() -> None:
    import pyarrow.parquet as pq  # imported lazily so --help works without pyarrow

    table = pq.read_table(PARQUET)
    if table.num_rows != EXPECTED_ROWS:
        sys.exit(f"expected {EXPECTED_ROWS} rows, got {table.num_rows}: file corrupt?")
    (OUT / "images").mkdir(parents=True, exist_ok=True)
    (OUT / "docs").mkdir(parents=True, exist_ok=True)

    for i, row in enumerate(table.to_pylist()):
        doc_id = f"cord-test-{i:03d}"
        gt = json.loads(row["ground_truth"])
        img_bytes = row["image"]["bytes"]
        img_path = OUT / "images" / f"{doc_id}.png"
        if not img_path.exists():
            from PIL import Image

            Image.open(io.BytesIO(img_bytes)).convert("RGB").save(img_path, "PNG")

        tokens = []
        for line in gt.get("valid_line", []):
            for w in line.get("words", []):
                q = w["quad"]
                xs = [q["x1"], q["x2"], q["x3"], q["x4"]]
                ys = [q["y1"], q["y2"], q["y3"], q["y4"]]
                tokens.append(
                    {
                        "text": w["text"],
                        "bbox": [min(xs), min(ys), max(xs), max(ys)],
                        "row_id": w.get("row_id"),
                        "category": line.get("category"),  # GT label, NOT shown to models
                    }
                )
        doc = {
            "doc_id": doc_id,
            "source": "naver-clova-ix/cord-v2 (test split, CC-BY-4.0)",
            "image": f"images/{doc_id}.png",
            "width": gt["meta"]["image_size"]["width"],
            "height": gt["meta"]["image_size"]["height"],
            "tokens": tokens,
            "gt_parse": gt["gt_parse"],
        }
        (OUT / "docs" / f"{doc_id}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), "utf-8")
    print(f"[done] {table.num_rows} receipts -> {OUT}")


if __name__ == "__main__":
    download()
    unpack()
