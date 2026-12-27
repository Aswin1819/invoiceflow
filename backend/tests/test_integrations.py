"""Regression tests for the deferred edge cases closed after the scenario pass:
three-decimal currencies, the supplier master (vendor vs PO), and OIDC sign-in.
See docs/edge-cases.md and DECISIONS.md D27-D29."""

from __future__ import annotations

import pytest

from app.money import adds_up, decimals, fmt, minor_unit, parse_amount, within_tolerance

from .test_scenarios import Synth
from .tokens import OTHER_KEY, as_user, token


@pytest.fixture
def synth(settings) -> Synth:
    return Synth(settings)


# --- three-decimal currencies (D29) ---------------------------------------------------
@pytest.mark.parametrize("cur", ["KWD", "BHD", "OMR", "JOD", "TND"])
def test_dinar_currencies_are_priced_in_thousandths(cur):
    assert decimals(cur) == 3 and minor_unit(cur) == 0.001


@pytest.mark.parametrize(
    ("text", "cur", "want"),
    [
        ("KWD 1.250", "KWD", 1.25),  # one dinar 250 fils, not 1,250 dinars
        ("1,250.500", "KWD", 1250.5),
        ("1.250,500", "BHD", 1250.5),
        ("OMR 12,345", "OMR", 12.345),
        ("Rp 1.250", "IDR", 1250.0),  # rupiah keeps the thousands reading
        ("1.250", None, 1250.0),
        ("12,345.678", "JOD", 12345.678),
    ],
)
def test_amounts_are_read_in_the_currency_they_are_printed_in(text, cur, want):
    assert parse_amount(text, cur) == want


def test_canonical_values_keep_their_fils():
    assert fmt(1.2555, "KWD") == "1.256" and fmt(1.25, "KWD") == "1.25" and fmt(1.255) == "1.255"
    assert fmt(4905.0, "SGD") == "4905" and fmt(12.345, "SGD") in ("12.35", "12.34")
    assert parse_amount(fmt(1.255, "KWD"), "KWD") == 1.255  # a stored value parses back unchanged


def test_dinar_tolerances_use_fils():
    assert adds_up(10.005, 10.0, "KWD") and not adds_up(10.02, 10.0, "KWD")
    assert within_tolerance(1.251, 1.25, 0.0, "KWD")  # one fils of print rounding
    assert not within_tolerance(1.252, 1.25, 0.0, "KWD")


PO_KWD = {
    "po_number": "PO-K-1",
    "vendor": "Gulf Coffee Roasters W.L.L.",
    "currency": "KWD",
    "lines": [{"description": "Espresso beans 1 kg", "quantity": 4, "unit_price": 6.125}],
    "gr_number": "GR-K-1",
    "gr_lines": [{"description": "Espresso beans 1 kg", "received_qty": 4}],
}


def kwd_invoice():
    fields = {
        "document_type": "invoice",
        "supplier_name": "Gulf Coffee Roasters W.L.L.",
        "invoice_number": "GCR-0091",
        "invoice_date": "05 Dec 2026",
        "currency": "KWD",
        "po_reference": "PO-K-1",
        "subtotal": "24.500",
        "total": "24.500",
    }
    return fields, [("Espresso beans 1 kg", 4, "6.125", "24.500")]


def test_a_kuwaiti_dinar_invoice_matches_and_keeps_its_fils(synth: Synth):
    synth.sync(PO_KWD)
    doc = synth.upload(*kwd_invoice())
    total = next(f for f in doc["fields"] if f["name"] == "total")
    assert total["value"] == "24.5" and not total["needs_review"]
    assert doc["line_items"][0]["unit_price"] == 6.125
    assert doc["match"]["status"] == "matched" and doc["match"]["currency"] == "KWD"
    # No KWD rate is configured, so the amount counts as above every limit: a manager decides.
    assert doc["status"] == "pending_approval"


# --- supplier master: vendor on the invoice vs vendor on the PO (D28) ------------------
from app.suppliers import name_key  # noqa: E402

SUPPLIERS = [
    {"code": "V-0001", "name": "PT Segar Pangan Nusantara", "aliases": ["Segar Pangan", "SPN Fresh"]},
    {"code": "V-0002", "name": "CV Kemasan Prima", "aliases": []},
]


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("PT. Kopi Gunung Mas Tbk", "kopi gunung mas"),
        ("Lumen Kitchen Equipment Pte. Ltd.", "LUMEN KITCHEN EQUIPMENT"),
        ("Gulf Coffee Roasters W.L.L.", "Gulf Coffee Roasters"),
        ("Müller & Söhne GmbH", "Muller and Sohne"),
        ("PT DapurLengkap", "PT Dapur Lengkap"),  # OCR lost a space
        ("Acme, Inc.", "ACME INC"),
    ],
)
def test_legal_forms_punctuation_and_case_do_not_matter(a, b):
    assert name_key(a) == name_key(b) != ""


def segar_invoice(supplier: str):
    fields = {
        "document_type": "invoice",
        "supplier_name": supplier,
        "invoice_number": f"INV/{abs(hash(supplier)) % 10000}",
        "invoice_date": "03 Dec 2026",
        "currency": "IDR",
        "po_reference": "PO-T-1",
        "subtotal": "3700000",
        "total": "3700000",
    }
    lines = [("Chicken breast", 50, "58000", "2900000"), ("Shallots", 20, "40000", "800000")]
    return fields, lines


def test_invoice_from_another_company_than_the_po_is_flagged(synth: Synth):
    from .test_scenarios import PO_SEGAR

    synth.sync(PO_SEGAR)
    synth.client.post("/api/suppliers", json=SUPPLIERS, headers=as_user("adam"))
    doc = synth.upload(*segar_invoice("CV Kemasan Prima"))
    assert doc["status"] == "exception" and doc["match"]["supplier"]["status"] == "mismatch"
    assert any("is with 'PT Segar Pangan Nusantara'" in i for i in doc["match"]["issues"])


def test_a_known_alias_is_not_flagged(synth: Synth):
    from .test_scenarios import PO_SEGAR

    synth.sync(PO_SEGAR)
    synth.client.post("/api/suppliers", json=SUPPLIERS, headers=as_user("adam"))
    doc = synth.upload(*segar_invoice("SPN Fresh"))
    assert doc["match"]["supplier"]["status"] == "alias" and doc["match"]["supplier"]["code"] == "V-0001"
    assert doc["status"] == "approved"


def test_a_supplier_not_in_the_master_is_compared_by_name(synth: Synth):
    from .test_scenarios import PO_SEGAR

    synth.sync(PO_SEGAR)
    doc = synth.upload(*segar_invoice("Segar Pangan Nusantara, PT."))
    assert doc["match"]["supplier"]["status"] == "same" and doc["status"] == "approved"
    other = synth.upload(*segar_invoice("Toko Sayur Makmur"))
    assert other["match"]["supplier"]["status"] == "mismatch" and other["status"] == "exception"


def test_adding_the_alias_later_releases_the_invoice(synth: Synth):
    from .test_scenarios import PO_SEGAR

    synth.sync(PO_SEGAR)
    doc = synth.upload(*segar_invoice("SPN Fresh"))
    assert doc["status"] == "exception"  # not in the master yet: an unknown name
    r = synth.client.post("/api/suppliers", json=SUPPLIERS, headers=as_user("adam")).json()
    assert doc["id"] in r["rechecked"]
    assert synth.client.get(f"/api/documents/{doc['id']}").json()["status"] == "approved"


# --- OIDC sign-in (D27) --------------------------------------------------------------
def _get(client, path: str, tok: str | None):
    return client.get(path, headers={"Authorization": f"Bearer {tok}"} if tok else {"Authorization": ""})


@pytest.mark.parametrize(
    ("tok", "why"),
    [
        (None, "no access token"),
        (token(exp=1_000_000), "expired"),
        (token(key=OTHER_KEY), "invalid"),  # signed by someone else's key
        (token(aud="some-other-api"), "invalid"),
        (token(iss="http://evil.test/realms/invoiceflow"), "invalid"),
    ],
)
def test_requests_without_a_valid_token_are_refused(make_client, tok, why):
    client, _ = make_client()
    r = _get(client, "/api/documents", tok)
    assert r.status_code == 401 and why in r.json()["detail"]


def test_public_endpoints_need_no_sign_in(make_client):
    client, _ = make_client()
    assert _get(client, "/api/health", None).status_code == 200
    assert _get(client, "/api/samples", None).status_code == 200  # the public CORD receipts


def test_roles_come_from_the_token_and_gate_the_erp_syncs(synth: Synth):
    assert synth.client.post("/api/suppliers", json=SUPPLIERS).status_code == 403  # clerk
    assert synth.client.post("/api/suppliers", json=SUPPLIERS, headers=as_user("mona")).status_code == 403
    assert synth.client.post("/api/suppliers", json=SUPPLIERS, headers=as_user("adam")).status_code == 200
    me = synth.client.get("/api/me", headers=as_user("mona")).json()
    assert me["role"] == "ap_manager" and me["approval_limit"] is None


def test_the_body_cannot_name_someone_else(synth: Synth):
    from .test_scenarios import PO_SGD, sgd_invoice

    synth.sync(PO_SGD)
    doc = synth.upload(*sgd_invoice())  # about IDR 58.9M: above the clerk's limit
    r = synth.client.post(f"/api/documents/{doc['id']}/approve", json={"reviewer": "mona"})
    assert r.status_code == 403 and "approval limit" in r.json()["detail"]
    r = synth.client.patch(
        f"/api/documents/{doc['id']}/fields/invoice_date", json={"value": "6 Dec", "reviewer": "mona"}
    )
    assert synth.client.get("/api/corrections").json()[0]["reviewer"] == "clara"


@pytest.fixture
def devidp(tmp_path, monkeypatch):
    import importlib
    import sys

    monkeypatch.setenv("DEVIDP_KEY_FILE", str(tmp_path / "devidp-key.pem"))
    sys.modules.pop("devidp.app", None)
    mod = importlib.import_module("devidp.app")
    from fastapi.testclient import TestClient

    return mod, TestClient(mod.app)


def test_full_pkce_sign_in_against_the_dev_idp_is_accepted_by_the_api(devidp, settings):
    import base64
    import hashlib
    from urllib.parse import parse_qs, urlparse

    import jwt
    from fastapi.testclient import TestClient

    from app.main import create_app

    mod, idp = devidp
    verifier = "v" * 64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {
        "client_id": "invoiceflow-web",
        "redirect_uri": "http://localhost:3101/callback",
        "response_type": "code",
        "scope": "openid",
        "state": "s1",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    assert idp.get(f"{mod.P}/auth", params=params).status_code == 200
    bad = idp.post(f"{mod.P}/auth", data={**params, "username": "mona", "password": "wrong"})
    assert bad.status_code == 401
    r = idp.post(
        f"{mod.P}/auth", data={**params, "username": "mona", "password": "mona-dev-pw"}, follow_redirects=False
    )
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["state"] == ["s1"]
    exchange = {"grant_type": "authorization_code", "code": q["code"][0], "client_id": "invoiceflow-web",
                "redirect_uri": params["redirect_uri"]}  # fmt: skip
    assert idp.post(f"{mod.P}/token", data={**exchange, "code_verifier": "x" * 64}).status_code == 400  # wrong proof
    # A code is single use, so start again for the real exchange.
    r = idp.post(
        f"{mod.P}/auth", data={**params, "username": "mona", "password": "mona-dev-pw"}, follow_redirects=False
    )
    exchange["code"] = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    tokens = idp.post(f"{mod.P}/token", data={**exchange, "code_verifier": verifier}).json()

    jwks = jwt.PyJWKSet.from_dict(idp.get(f"{mod.P}/certs").json())

    def key_from_idp(tok, _settings):
        return jwks[jwt.get_unverified_header(tok)["kid"]].key

    api = TestClient(create_app(settings, key_for=key_from_idp))
    me = api.get("/api/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}).json()
    assert me["id"] == "mona" and me["role"] == "ap_manager"


def test_the_password_grant_is_only_for_the_dev_scripts_client(devidp):
    mod, idp = devidp
    form = {"grant_type": "password", "username": "adam", "password": "adam-dev-pw"}
    assert idp.post(f"{mod.P}/token", data={**form, "client_id": "invoiceflow-web"}).status_code == 400
    assert "access_token" in idp.post(f"{mod.P}/token", data={**form, "client_id": "invoiceflow-cli"}).json()
