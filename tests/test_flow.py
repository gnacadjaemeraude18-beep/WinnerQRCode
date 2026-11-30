import hashlib
import hmac
import json
import os

os.environ["WINNERQR_AUTOSTART"] = "0"
import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import create_app

STAFF = {"X-Staff-Key": "dev-staff-key"}
ONE_POULET = {"lines": [{"item_id": 1, "qty": 1}]}


@pytest.fixture
def app(tmp_path):
    path = str(tmp_path / "t.db")
    app = create_app(path)
    conn = connect(path)
    conn.execute("INSERT INTO cards(number, token) VALUES (7, 'tok7')")
    conn.commit()
    return app


def phone(app):
    return TestClient(app, base_url="http://testserver")


def test_unpaid_order_never_reaches_kitchen(app):
    c = phone(app)
    assert c.get("/c/tok7").status_code == 200
    r = c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 2}]}).json()
    assert r["total"] == 7000 and r["status"] == "en_attente_paiement"
    assert c.get("/api/kitchen", headers=STAFF).json() == []  # rien ne passe sans paiement
    assert c.post(f"/api/kitchen/{r['order_id']}/next", headers=STAFF).status_code == 400


def test_paid_order_flows_through_kitchen(app):
    c = phone(app)
    c.get("/c/tok7")
    r = c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 2}, {"item_id": 4, "qty": 1}]}).json()
    oid = r["order_id"]
    assert c.post(f"/api/dev/pay/{oid}").json()["ok"]
    k = c.get("/api/kitchen", headers=STAFF).json()
    assert k[0]["card_number"] == 7 and len(k[0]["lines"]) == 2
    for expected in ("en_preparation", "prete", "servie"):
        assert c.post(f"/api/kitchen/{oid}/next", headers=STAFF).json()["status"] == expected
    assert c.get("/api/kitchen", headers=STAFF).json() == []


def test_no_card_state_two_phones_can_order_and_each_sees_only_its_own(app):
    a, b = phone(app), phone(app)
    a.get("/c/tok7"); b.get("/c/tok7")  # pas de verrou : la boîte fait foi
    oa = a.post("/api/orders", json=ONE_POULET).json()["order_id"]
    ob = b.post("/api/orders", json=ONE_POULET).json()["order_id"]
    assert a.get(f"/api/orders/{oa}").status_code == 200
    assert a.get(f"/api/orders/{ob}").status_code == 404  # on ne voit que ses commandes


def test_order_requires_a_scan_first(app):
    assert phone(app).post("/api/orders", json=ONE_POULET).status_code == 401
    assert phone(app).get("/c/inconnu").status_code == 404


def test_webhook_requires_valid_signature(app):
    c = phone(app)
    c.get("/c/tok7")
    oid = c.post("/api/orders", json={"lines": [{"item_id": 3, "qty": 1}]}).json()["order_id"]
    body = json.dumps({"order_id": oid, "status": "success"}).encode()
    assert c.post("/api/payments/webhook", content=body, headers={"X-Signature": "faux"}).status_code == 401
    sig = hmac.new(b"dev-payment-secret", body, hashlib.sha256).hexdigest()
    assert c.post("/api/payments/webhook", content=body, headers={"X-Signature": sig}).json()["ok"]
    assert c.get(f"/api/orders/{oid}").json()["status"] == "payee"


def test_staff_endpoints_need_key(app):
    assert phone(app).get("/api/kitchen").status_code == 401


def test_cash_client_goes_through_the_cashier(app):
    c = phone(app)
    c.get("/c/tok7")
    oid = c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 2}]}).json()["order_id"]
    pend = c.get("/api/cashier/pending", headers=STAFF).json()
    assert pend[0]["card_number"] == 7 and pend[0]["total"] == 7000
    assert c.get("/api/kitchen", headers=STAFF).json() == []  # pas encore payé
    assert c.post(f"/api/cashier/{oid}/cash", headers=STAFF).json()["status"] == "payee"
    assert len(c.get("/api/kitchen", headers=STAFF).json()) == 1
    assert c.get("/api/cashier/pending", headers=STAFF).json() == []
    assert c.post(f"/api/cashier/{oid}/cash", headers=STAFF).status_code == 400  # pas deux fois


def test_cashier_endpoints_need_staff_key(app):
    c = phone(app)
    assert c.get("/api/cashier/pending").status_code == 401
    assert c.post("/api/cashier/1/cash").status_code == 401  # un client ne peut pas se déclarer payé


def test_dashboard_counts_only_paid_orders(app):
    c = phone(app)
    c.get("/c/tok7")
    o1 = c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 2}]}).json()["order_id"]  # 7000
    o2 = c.post("/api/orders", json={"lines": [{"item_id": 4, "qty": 1}]}).json()["order_id"]  # 500
    c.post("/api/orders", json=ONE_POULET)  # jamais payée
    c.post(f"/api/cashier/{o1}/cash", headers=STAFF)
    c.post(f"/api/dev/pay/{o2}")
    d = c.get("/api/dashboard", headers=STAFF).json()
    assert d["revenue"] == 7500 and d["orders"] == 2 and d["pending"] == 1
    assert d["by_method"]["cash"] == 7000
    assert d["top_items"][0]["name"] == "Poulet braisé"
    assert c.get("/api/dashboard").status_code == 401


def test_staff_pages_are_served(app):
    c = phone(app)
    for page in ("cuisine", "caisse", "patron"):
        r = c.get(f"/{page}")
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert c.get("/static/staff.js").status_code == 200
