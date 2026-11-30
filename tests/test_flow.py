import hashlib
import hmac
import json
import os

os.environ["WINNERQR_AUTOSTART"] = "0"
import pytest
from fastapi.testclient import TestClient

from app.auth import hash_password
from app.db import connect
from app.main import create_app

ONE_POULET = {"lines": [{"item_id": 1, "qty": 1}]}
PW = "motdepasse1"


@pytest.fixture
def app(tmp_path):
    path = str(tmp_path / "t.db")
    app = create_app(path)
    conn = connect(path)
    conn.execute("INSERT INTO cards(number, token) VALUES (7, 'tok7')")
    for name, role in [("mama", "patron"), ("awa", "caissier"), ("koffi", "caissier"), ("chef", "cuisine")]:
        salt, digest = hash_password(PW)
        conn.execute("INSERT INTO users(name, role, pw_salt, pw_hash) VALUES (?,?,?,?)",
                     (name, role, salt, digest))
    conn.commit()
    return app


def phone(app):
    """Un client : téléphone avec son cookie, sans compte."""
    return TestClient(app, base_url="http://testserver")


def login(app, name, password=PW):
    c = phone(app)
    r = c.post("/api/login", json={"name": name, "password": password})
    assert r.status_code == 200, r.text
    return c


def test_unpaid_order_never_reaches_kitchen(app):
    c, chef = phone(app), login(app, "chef")
    assert c.get("/c/tok7").status_code == 200
    r = c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 2}]}).json()
    assert r["total"] == 7000 and r["status"] == "en_attente_paiement"
    assert chef.get("/api/kitchen").json() == []  # rien ne passe sans paiement
    assert chef.post(f"/api/kitchen/{r['order_id']}/next").status_code == 400


def test_paid_order_flows_through_kitchen(app):
    c, chef = phone(app), login(app, "chef")
    c.get("/c/tok7")
    oid = c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 2}, {"item_id": 4, "qty": 1}]}).json()["order_id"]
    assert c.post(f"/api/dev/pay/{oid}").json()["ok"]
    k = chef.get("/api/kitchen").json()
    assert k[0]["card_number"] == 7 and len(k[0]["lines"]) == 2
    for expected in ("en_preparation", "prete", "servie"):
        assert chef.post(f"/api/kitchen/{oid}/next").json()["status"] == expected
    assert chef.get("/api/kitchen").json() == []


def test_two_phones_can_order_and_each_sees_only_its_own(app):
    a, b = phone(app), phone(app)
    a.get("/c/tok7"); b.get("/c/tok7")
    oa = a.post("/api/orders", json=ONE_POULET).json()["order_id"]
    ob = b.post("/api/orders", json=ONE_POULET).json()["order_id"]
    assert a.get(f"/api/orders/{oa}").status_code == 200
    assert a.get(f"/api/orders/{ob}").status_code == 404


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


def test_login_required_and_roles_enforced(app):
    anon, awa, chef = phone(app), login(app, "awa"), login(app, "chef")
    assert anon.get("/api/kitchen").status_code == 401
    assert anon.get("/api/cashier/pending").status_code == 401
    assert awa.get("/api/kitchen").status_code == 403           # caissier != cuisine
    assert chef.get("/api/cashier/pending").status_code == 403  # cuisine != caisse
    assert awa.get("/api/dashboard").status_code == 403         # tableau de bord = patron
    assert awa.get("/api/users").status_code == 403


def test_patron_can_access_everything(app):
    mama = login(app, "mama")
    for path in ("/api/kitchen", "/api/cashier/pending", "/api/dashboard", "/api/users"):
        assert mama.get(path).status_code == 200


def test_each_cash_payment_remembers_which_cashier_took_it(app):
    c, awa, koffi, mama = phone(app), login(app, "awa"), login(app, "koffi"), login(app, "mama")
    c.get("/c/tok7")
    o1 = c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 2}]}).json()["order_id"]  # 7000
    o2 = c.post("/api/orders", json={"lines": [{"item_id": 4, "qty": 1}]}).json()["order_id"]  # 500
    pend = awa.get("/api/cashier/pending").json()
    assert pend[0]["card_number"] == 7 and pend[0]["total"] == 7000
    assert awa.post(f"/api/cashier/{o1}/cash").json()["status"] == "payee"
    assert koffi.post(f"/api/cashier/{o2}/cash").json()["status"] == "payee"
    assert awa.post(f"/api/cashier/{o1}/cash").status_code == 400  # pas deux fois
    d = mama.get("/api/dashboard").json()
    assert d["by_method"]["cash"] == 7500 and d["orders"] == 2
    assert {r["name"]: r["total"] for r in d["cash_by_cashier"]} == {"awa": 7000, "koffi": 500}


def test_dashboard_counts_only_paid_orders(app):
    c, mama = phone(app), login(app, "mama")
    c.get("/c/tok7")
    o = c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 2}]}).json()["order_id"]
    c.post("/api/orders", json=ONE_POULET)  # jamais payée
    c.post(f"/api/dev/pay/{o}")
    d = mama.get("/api/dashboard").json()
    assert d["revenue"] == 7000 and d["orders"] == 1 and d["pending"] == 1
    assert d["top_items"][0]["name"] == "Poulet braisé"


def test_bad_password_and_lockout(app):
    c = phone(app)
    assert c.post("/api/login", json={"name": "awa", "password": "faux"}).status_code == 401
    assert c.post("/api/login", json={"name": "inconnu", "password": PW}).status_code == 401
    for _ in range(4):
        c.post("/api/login", json={"name": "awa", "password": "faux"})
    assert c.post("/api/login", json={"name": "awa", "password": PW}).status_code == 429  # bloquée 5 min


def test_patron_creates_and_deactivates_accounts(app):
    mama, awa = login(app, "mama"), login(app, "awa")
    assert awa.post("/api/users", json={"name": "nouveau", "role": "caissier", "password": PW}).status_code == 403
    assert mama.post("/api/users", json={"name": "nouveau", "role": "pirate", "password": PW}).status_code == 400
    assert mama.post("/api/users", json={"name": "nouveau", "role": "caissier", "password": PW}).status_code == 200
    assert mama.post("/api/users", json={"name": "nouveau", "role": "caissier", "password": PW}).status_code == 409
    n = login(app, "nouveau")
    uid = next(u["id"] for u in mama.get("/api/users").json() if u["name"] == "nouveau")
    mama.post(f"/api/users/{uid}/deactivate")
    assert n.get("/api/cashier/pending").status_code == 401  # session coupée aussitôt
    assert phone(app).post("/api/login", json={"name": "nouveau", "password": PW}).status_code == 401


def test_logout_ends_session(app):
    awa = login(app, "awa")
    assert awa.get("/api/me").json() == {"name": "awa", "role": "caissier"}
    awa.post("/api/logout")
    assert awa.get("/api/me").status_code == 401


def test_staff_pages_are_served(app):
    c = phone(app)
    for page in ("cuisine", "caisse", "patron", "comptes"):
        r = c.get(f"/{page}")
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert c.get("/static/staff.js").status_code == 200


def test_patron_resets_password_and_reactivates(app):
    mama, awa = login(app, "mama"), login(app, "awa")
    uid = next(u["id"] for u in mama.get("/api/users").json() if u["name"] == "awa")
    assert awa.post(f"/api/users/{uid}/password", json={"password": "nouveau123"}).status_code == 403
    assert mama.post(f"/api/users/{uid}/password", json={"password": "court"}).status_code == 422
    assert mama.post(f"/api/users/{uid}/password", json={"password": "nouveau123"}).status_code == 200
    assert awa.get("/api/me").status_code == 401  # ses anciennes sessions sont coupées
    assert phone(app).post("/api/login", json={"name": "awa", "password": PW}).status_code == 401
    assert phone(app).post("/api/login", json={"name": "awa", "password": "nouveau123"}).status_code == 200
    mama.post(f"/api/users/{uid}/deactivate")
    assert phone(app).post("/api/login", json={"name": "awa", "password": "nouveau123"}).status_code == 401
    assert mama.post(f"/api/users/{uid}/reactivate").status_code == 200
    assert phone(app).post("/api/login", json={"name": "awa", "password": "nouveau123"}).status_code == 200
    assert mama.post("/api/users/999/reactivate").status_code == 404


def test_patron_keeps_own_session_when_changing_own_password(app):
    mama = login(app, "mama")
    mid = next(u["id"] for u in mama.get("/api/users").json() if u["name"] == "mama")
    assert mama.post(f"/api/users/{mid}/password", json={"password": "nouveau123"}).status_code == 200
    assert mama.get("/api/me").status_code == 200
    assert mama.post(f"/api/users/{mid}/deactivate").status_code == 400  # pas son propre compte
