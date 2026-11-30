import hashlib
import hmac
import json
import os

os.environ["WINNERQR_AUTOSTART"] = "0"
import pytest
from fastapi.testclient import TestClient

from app.main import create_app

STAFF = {"X-Staff-Key": "dev-staff-key"}


@pytest.fixture
def env(tmp_path):
    app = create_app(str(tmp_path / "t.db"))
    from app.db import connect
    conn = connect(str(tmp_path / "t.db"))
    conn.execute("INSERT INTO cards(number, token) VALUES (7, 'tok7')")
    conn.commit()
    return app


def client(app):
    return TestClient(app, base_url="http://testserver")


def test_unpaid_order_never_reaches_kitchen(env):
    c = client(env)
    assert c.get("/c/tok7").status_code == 200
    r = c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 2}]}).json()
    assert r["total"] == 7000 and r["status"] == "en_attente_paiement"
    assert c.get("/api/kitchen", headers=STAFF).json() == []  # rien ne passe sans paiement
    assert c.post(f"/api/kitchen/{r['order_id']}/next", headers=STAFF).status_code == 400


def test_paid_order_flows_through_kitchen(env):
    c = client(env)
    c.get("/c/tok7")
    oid = c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 2}, {"item_id": 4, "qty": 1}]}).json()["order_id"]
    assert c.post(f"/api/dev/pay/{oid}").json()["ok"]
    k = c.get("/api/kitchen", headers=STAFF).json()
    assert k[0]["card_number"] == 7 and len(k[0]["lines"]) == 2
    for expected in ("en_preparation", "prete", "servie"):
        assert c.post(f"/api/kitchen/{oid}/next", headers=STAFF).json()["status"] == expected
    assert c.get("/api/kitchen", headers=STAFF).json() == []


def test_card_locked_to_first_phone(env):
    a, b = client(env), client(env)
    assert a.get("/c/tok7").status_code == 200
    assert b.get("/c/tok7").status_code == 409  # une photo du QR ne sert à rien
    assert b.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 1}]}).status_code == 401


def test_release_frees_the_card(env):
    a, b = client(env), client(env)
    a.get("/c/tok7")
    a.post("/api/cards/7/release", headers=STAFF)
    assert b.get("/c/tok7").status_code == 200
    assert a.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 1}]}).status_code == 401


def test_webhook_requires_valid_signature(env):
    c = client(env)
    c.get("/c/tok7")
    oid = c.post("/api/orders", json={"lines": [{"item_id": 3, "qty": 1}]}).json()["order_id"]
    body = json.dumps({"order_id": oid, "status": "success"}).encode()
    assert c.post("/api/payments/webhook", content=body, headers={"X-Signature": "faux"}).status_code == 401
    sig = hmac.new(b"dev-payment-secret", body, hashlib.sha256).hexdigest()
    assert c.post("/api/payments/webhook", content=body, headers={"X-Signature": sig}).json()["ok"]
    assert c.get(f"/api/orders/{oid}").json()["status"] == "payee"


def test_staff_endpoints_need_key(env):
    assert client(env).get("/api/kitchen").status_code == 401
