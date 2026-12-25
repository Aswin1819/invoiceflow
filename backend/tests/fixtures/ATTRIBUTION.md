# Fixture attribution

`cord/` contains three receipts (images, OCR words, labels) from **CORD-v2**
(Park et al., "CORD: A Consolidated Receipt Dataset for Post-OCR Parsing", 2019),
distributed by NAVER Clova at https://huggingface.co/datasets/naver-clova-ix/cord-v2
under **CC-BY-4.0**. They were reformatted by `scripts/fetch_data.py`; content is unchanged.

`derived/purchase_orders.json` is **synthetic**, generated from those receipts by
`scripts/derive_pos.py`.
