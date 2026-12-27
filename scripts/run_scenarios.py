"""Drive the real-world scenarios in docs/scenarios.md through the running API.

    python scripts/run_scenarios.py                       # API at http://localhost:8101
    python scripts/run_scenarios.py --api http://host:8101 --out scenarios/results/run.json

It does what the AP team would do, step by step, through the same HTTP endpoints the
web UI uses: the ERP sync loads the POs, invoices are uploaded, the clerk and the
finance manager correct, approve and reject, the ERP sends a late goods receipt,
and approved invoices are exported. Each step records what was expected and what
the system actually did. Start from an empty database: the duplicate checks
depend on what was received before.

Everything it sends is synthetic (scripts/make_scenarios.py).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from make_scenarios import build  # noqa: E402

INVOICES = ROOT / "scenarios" / "invoices"
CLERK, MANAGER, ADMIN = "clara", "mona", "adam"  # demo users in deploy/keycloak/realm-invoiceflow.json
REALM_FILE = ROOT / "deploy" / "keycloak" / "realm-invoiceflow.json"


@dataclass
class Step:
    scenario: str
    action: str
    expected: str
    actual: str = ""
    ok: bool = False
    seconds: float = 0.0
    detail: dict = field(default_factory=dict)


def sign_in(idp: str, username: str) -> str:
    """An access token for a demo user, from Keycloak or the dev IdP. Uses the dev-only
    `invoiceflow-cli` client (password grant), so a script needs no browser. The demo
    passwords are read from the realm file, where they are already public."""
    realm = json.loads(REALM_FILE.read_text("utf-8"))
    user = next(u for u in realm["users"] if u["username"] == username)
    password = next(c["value"] for c in user["credentials"] if c["type"] == "password")
    r = httpx.post(
        f"{idp.rstrip('/')}/protocol/openid-connect/token",
        data={"grant_type": "password", "client_id": "invoiceflow-cli", "username": username, "password": password},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["access_token"]


class Run:
    def __init__(self, api: str, idp: str):
        self.auth = {u: {"Authorization": f"Bearer {sign_in(idp, u)}"} for u in (CLERK, MANAGER, ADMIN)}
        self.http = httpx.Client(base_url=api, timeout=600, headers=self.auth[CLERK])
        self.steps: list[Step] = []
        self.truth = {inv.file: inv for inv, _ in build()[0]}
        self.docs: dict[str, dict] = {}

    # --- helpers -------------------------------------------------------------
    def step(self, scenario: str, action: str, expected: str, fn) -> dict | None:
        st = Step(scenario, action, expected)
        t0 = time.perf_counter()
        try:
            st.actual, st.ok, st.detail = fn()
        except Exception as e:  # a failed step is a finding, not a crash
            st.actual, st.ok = f"error: {e}", False
        st.seconds = round(time.perf_counter() - t0, 1)
        self.steps.append(st)
        print(f"[{'ok' if st.ok else 'XX'}] {scenario}: {action} -> {st.actual}  ({st.seconds}s)")
        return st.detail

    def upload(self, name: str) -> dict:
        mime = {"pdf": "application/pdf", "jpg": "image/jpeg"}.get(name.rsplit(".", 1)[-1], "image/png")
        r = self.http.post("/api/documents", files={"file": (name, (INVOICES / name).read_bytes(), mime)})
        r.raise_for_status()
        self.docs[name] = r.json()
        return r.json()

    def doc(self, name: str) -> dict:
        d = self.http.get(f"/api/documents/{self.docs[name]['id']}").json()
        self.docs[name] = d
        return d

    def post(self, name: str, action: str, body: dict, user: str = CLERK) -> httpx.Response:
        d = self.docs[name]
        return self.http.post(
            f"/api/documents/{d['id']}/{action}",
            json={**body, "expected_version": d["version"]},
            headers=self.auth[user],
        )

    @staticmethod
    def summary(d: dict) -> str:
        bits = [d["status"], f"match {d['match']['status']}"]
        if d.get("llm", {}).get("latency_ms"):
            bits.append(f"read in {d['llm']['latency_ms'] / 1000:.0f}s")
        if d["duplicate"]["is_duplicate"]:
            bits.append(f"duplicate of #{d['duplicate']['duplicate_of']}")
        flagged = [f["name"] for f in d["fields"] if f["needs_review"]]
        flagged += [f"line {l['idx'] + 1}" for l in d["line_items"] if l["needs_review"]]
        if flagged:
            bits.append("flagged: " + ", ".join(flagged))
        return "; ".join(bits)

    def expect_status(self, name: str, *statuses: str) -> tuple[str, bool, dict]:
        d = self.doc(name)
        return self.summary(d), d["status"] in statuses, {"id": d["id"], "issues": d["match"]["issues"]}

    def fix_flagged(self, name: str) -> list[str]:
        """What the clerk does on the review screen: compare each flagged value with
        the paper and type the right one. The paper here is the generator's data."""
        inv, changes = self.truth[name], []
        truth = {
            "subtotal": inv.subtotal,
            "tax": inv.tax if inv.tax_label else None,
            "total": inv.total,
            "invoice_number": inv.number,
            "supplier_name": inv.supplier,
            "invoice_date": inv.date,
            "po_reference": inv.po,
            "currency": "SGD" if inv.money.__name__ == "sgd" else "IDR",
            "document_type": "credit_note" if inv.title != "INVOICE" else "invoice",
        }
        d = self.doc(name)
        for f in d["fields"]:
            if f["needs_review"] and f["name"] in truth:
                v = truth[f["name"]]
                self._patch(name, f"fields/{f['name']}", {"value": None if v is None else str(v)})
                changes.append(f"{f['name']}: {f['value']!r} -> {v!r}")
        d = self.doc(name)
        for li in d["line_items"]:
            if li["needs_review"] and li["idx"] < len(inv.lines):
                t = inv.lines[li["idx"]]
                body = {"description": t.description, "quantity": t.qty, "unit_price": t.price, "amount": t.amount}
                self._patch(name, f"line-items/{li['idx']}", body)
                changes.append(
                    f"line {li['idx'] + 1}: {li['description']!r} {li['amount']} -> {t.description!r} {t.amount}"
                )
        return changes

    def _patch(self, name: str, path: str, body: dict) -> None:
        d = self.docs[name]
        r = self.http.patch(f"/api/documents/{d['id']}/{path}", json={**body, "expected_version": d["version"]})
        r.raise_for_status()
        self.docs[name] = r.json()

    # --- the scenarios -------------------------------------------------------
    def run(self) -> None:
        pos = json.loads((ROOT / "scenarios" / "purchase_orders.json").read_text("utf-8"))
        self.step("setup", "ERP sync loads 8 POs and goods receipts", "8 created", lambda: self._sync(pos))
        self.s1()
        self.s2()
        self.s3(pos)
        self.s4()
        self.s5()
        self.s6()
        self.s7()
        self.s8()
        self.step("month end", "export approved invoices to the ERP", "bills plus one vendor credit", self._export)

    def _sync(self, pos: list[dict]):
        suppliers = json.loads((ROOT / "scenarios" / "suppliers.json").read_text("utf-8"))
        self.http.post("/api/suppliers", json=suppliers, headers=self.auth[ADMIN]).raise_for_status()
        r = self.http.post("/api/purchase-orders", json=pos, headers=self.auth[ADMIN]).json()
        return f"{r['created']} created, {r['updated']} updated", r["created"] + r["updated"] == len(pos), r

    def s1(self):
        S = "S1 clean match"
        self.step(
            S,
            "upload Kopi Gunung Mas invoice",
            "approved (auto)",
            lambda: (
                self.summary(self.upload("s1-kopi-clean.png")),
                self.docs["s1-kopi-clean.png"]["status"] == "approved",
                {},
            ),
        )

    def s2(self):
        S, n = "S2 price mismatch", "s2-segar-price.png"
        self.upload(n)
        self.step(
            S,
            "upload Segar Pangan invoice (chicken +6.9%, shallots +1.0%)",
            "exception: chicken price_mismatch, shallots ok",
            lambda: self._s2_check(n),
        )

        def clerk_override():
            r = self.post(n, "approve", {"override_reason": "price agreed by phone"}, CLERK)
            return f"HTTP {r.status_code}: {r.json().get('detail')}", r.status_code == 403, {}

        def manager_override():
            reason = "Purchasing confirmed: supplier will send a credit note for the 4,000/kg difference"
            r = self.post(n, "approve", {"override_reason": reason}, MANAGER)
            self.docs[n] = r.json() if r.status_code == 200 else self.docs[n]
            return f"HTTP {r.status_code}: {self.docs[n]['status']}", r.status_code == 200, {}

        self.step(S, "clerk tries to approve with an override", "403: only a manager may override", clerk_override)
        self.step(S, "finance manager approves with override", "approved", manager_override)

    def _s2_check(self, n):
        d = self.doc(n)
        lines = {l["description"]: l["status"] for l in d["match"]["lines"]}
        ok = d["status"] == "exception" and any("hicken" in k and v == "price_mismatch" for k, v in lines.items())
        ok = ok and any("hallot" in k and v == "ok" for k, v in lines.items())
        return self.summary(d) + f"; lines {lines}", ok, {"issues": d["match"]["issues"]}

    def s3(self, pos):
        S = "S3 partial delivery"
        self.upload("s3a-kemasan-partial.png")
        self.step(
            S,
            "upload Kemasan Prima invoice for 500 boxes (300 received)",
            "exception: qty_over_received",
            lambda: self.expect_status("s3a-kemasan-partial.png", "exception"),
        )

        def reject():
            r = self.post(
                "s3a-kemasan-partial.png",
                "reject",
                {"reason": "only 300 boxes received; asked supplier for a corrected invoice"},
            )
            return f"HTTP {r.status_code}: {r.json()['status']}", r.json()["status"] == "rejected", {}

        self.step(S, "clerk rejects it and asks for a corrected invoice", "rejected", reject)
        self.upload("s3b-kemasan-corrected.png")
        self.step(
            S,
            "upload corrected invoice for the 300 boxes",
            "approved (auto)",
            lambda: self.expect_status("s3b-kemasan-corrected.png", "approved"),
        )
        self.upload("s3c-kemasan-rest.png")
        self.step(
            S,
            "upload invoice for the other 200 boxes before they arrive",
            "exception: 300 already billed",
            lambda: self.expect_status("s3c-kemasan-rest.png", "exception"),
        )
        late = [dict(p) for p in pos if p["po_number"] == "PO-NR-2026-0103"]
        late[0]["gr_lines"] = [
            {**g, "received_qty": 500 if "box" in g["description"] else g["received_qty"]} for g in late[0]["gr_lines"]
        ]

        def late_gr():
            r = self.http.post("/api/purchase-orders", json=late, headers=self.auth[ADMIN]).json()
            st, ok, _ = self.expect_status("s3c-kemasan-rest.png", "approved")
            return f"rechecked {r['rechecked']}; {st}", ok, r

        self.step(S, "ERP sync posts the second goods receipt (200 more boxes)", "re-checked and approved", late_gr)

    def s4(self):
        S = "S4 duplicates"
        self.upload("s4a-bersih.png")
        self.step(
            S,
            "upload Bersih Selalu INV-0912",
            "approved (auto)",
            lambda: self.expect_status("s4a-bersih.png", "approved"),
        )
        self.upload("s4b-bersih-resent.png")
        self.step(
            S,
            "same bill re-sent two weeks later as INV-0927",
            "duplicate",
            lambda: self.expect_status("s4b-bersih-resent.png", "duplicate"),
        )

        def reject():
            r = self.post("s4b-bersih-resent.png", "reject", {"reason": "duplicate of INV-0912"}, CLERK)
            return f"HTTP {r.status_code}: {r.json()['status']}", r.json()["status"] == "rejected", {}

        self.step(S, "clerk rejects the duplicate", "rejected", reject)
        self.upload("s4c-sumber-es.png")

        def other_supplier():
            st, ok, det = self.expect_status("s4c-sumber-es.png", "approved")
            notes = [e["detail"] for e in self.docs["s4c-sumber-es.png"]["events"] if e["kind"] == "note"]
            return st + (f"; note: {notes[0]}" if notes else ""), ok, det

        self.step(S, "Sumber Es also sends an INV-0912", "approved, not a duplicate", other_supplier)

    def s5(self):
        S, n = "S5 foreign currency", "s5-lumen-sgd.png"
        self.upload(n)
        self.step(
            S,
            "upload Lumen SGD invoice with GST (about IDR 58.9M)",
            "pending_approval",
            lambda: self.expect_status(n, "pending_approval"),
        )
        stale = self.docs[n]["version"]

        def clerk():
            r = self.post(n, "approve", {}, CLERK)
            return f"HTTP {r.status_code}: {r.json().get('detail')}", r.status_code == 403, {}

        def manager():
            r = self.post(n, "approve", {}, MANAGER)
            self.docs[n] = r.json() if r.status_code == 200 else self.docs[n]
            return f"HTTP {r.status_code}: {self.docs[n]['status']}", r.status_code == 200, {}

        def stale_edit():
            d = self.docs[n]
            r = self.http.patch(
                f"/api/documents/{d['id']}/fields/invoice_date",
                json={"value": "07 Dec 2026", "expected_version": stale},
            )
            return f"HTTP {r.status_code}: {r.json().get('detail')}", r.status_code == 409, {}

        self.step(S, "clerk tries to approve", "403: above the clerk's limit", clerk)
        self.step(S, "finance manager approves", "approved", manager)
        self.step(S, "clerk saves an edit from the screen opened before the approval", "409: reload", stale_edit)

    def s6(self):
        S, n = "S6 phone photo", "s6-segar-photo.jpg"
        self.upload(n)
        self.step(
            S,
            "upload a dim, tilted, blurred phone photo",
            "needs_review (flagged values)",
            lambda: self.expect_status(n, "needs_review", "exception"),
        )

        def fix():
            changes = self.fix_flagged(n)
            d = self.doc(n)
            return f"{len(changes)} corrections -> {self.summary(d)}", d["status"] == "approved", {"changes": changes}

        self.step(S, "clerk corrects the flagged values from the paper", "approved", fix)

    def s7(self):
        S, n = "S7 credit note", "s7-segar-credit.png"
        self.upload(n)
        self.step(
            S,
            "upload Segar Pangan credit note for the chicken price",
            "exception: credit note, not paid",
            lambda: self.expect_status(n, "exception"),
        )

        def approve():
            r = self.post(n, "approve", {}, CLERK)
            self.docs[n] = r.json() if r.status_code == 200 else self.docs[n]
            return f"HTTP {r.status_code}: {self.docs[n]['status']}", r.status_code == 200, {}

        self.step(S, "clerk approves it as a supplier credit", "approved", approve)

    def s8(self):
        S, n = "S8 multi-page PDF, no PO", "s8-dapur-multipage.pdf"
        self.upload(n)
        self.step(
            S,
            "upload a 2-page scanned PDF with 26 lines and no PO number",
            "PO found by its lines; approved",
            lambda: self._s8_check(n),
        )

    def _s8_check(self, n):
        d = self.doc(n)
        po = next(f for f in d["fields"] if f["name"] == "po_number")
        ok = d["po_number"] == "PO-NR-2026-0108" and d["status"] in ("approved", "needs_review")
        return f"{self.summary(d)}; PO {po['value']} ({po['reasons']}); {len(d['line_items'])} lines", ok, {}

    def _export(self):
        b = self.http.post("/api/exports", json={}).json()
        bills = self.http.get("/mock-erp/bills").json()
        kinds = [x["payload"].get("type") for x in bills]
        return (
            f"batch {b['id']}: {b['count']} documents; ERP has {kinds.count('bill')} bills,"
            f" {kinds.count('vendor_credit')} vendor credit(s)",
            "vendor_credit" in kinds,
            {"bills": [(x["bill_id"], x["payload"].get("type"), x["payload"].get("total")) for x in bills]},
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8101")
    ap.add_argument("--idp", default="http://localhost:8301/realms/invoiceflow", help="OIDC issuer URL")
    ap.add_argument("--out", type=Path, default=ROOT / "scenarios" / "results" / "run.json")
    args = ap.parse_args()
    run = Run(args.api, args.idp)
    health = run.http.get("/api/health").json()
    run.run()
    stats = run.http.get("/api/stats").json()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps({"llm": health, "stats": stats, "steps": [asdict(s) for s in run.steps]}, indent=1), "utf-8"
    )
    passed = sum(s.ok for s in run.steps)
    print(f"\n{passed}/{len(run.steps)} steps as expected. Stats: {stats}")


if __name__ == "__main__":
    main()
