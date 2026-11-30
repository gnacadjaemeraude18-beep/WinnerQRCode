import hashlib
import hmac
import json
import os

os.environ["WINNERQR_AUTOSTART"] = "0"
import pytest
from fastapi.testclient import TestClient

from app.auth import hash_password
from app.db import DEMO_MENU, connect
from app.main import create_app

PW = "motdepasse1"
ONE = {"lines": [{"item_id": 1, "qty": 1}]}


@pytest.fixture
def app(tmp_path):
    """Deux restaurants : « mama » (id 1) et « bobo » (id 2), chacun avec sa carte 7,
    son menu, et son équipe. Plus un administrateur de plateforme."""
    path = str(tmp_path / "t.db")
    app = create_app(path)
    conn = connect(path)

    def user(rid, name, role):
        salt, digest = hash_password(PW)
        conn.execute("INSERT INTO users(restaurant_id, name, role, pw_salt, pw_hash) VALUES (?,?,?,?,?)",
                     (rid, name, role, salt, digest))

    for rid, slug in ((1, "mama"), (2, "bobo")):
        conn.execute("INSERT INTO restaurants(id, slug, name) VALUES (?,?,?)", (rid, slug, slug.title()))
        conn.execute("INSERT INTO cards(restaurant_id, number, token) VALUES (?,7,?)", (rid, f"tok-{slug}"))
        conn.executemany("INSERT INTO menu_items(restaurant_id, name, price) VALUES (?,?,?)",
                         [(rid, n, p) for n, p in DEMO_MENU])
        user(rid, "patron", "patron"); user(rid, "awa", "caissier"); user(rid, "chef", "cuisine")
    user(2, "koffi", "caissier")
    user(None, "root", "admin")
    conn.commit()
    return app


def web(app):
    return TestClient(app, base_url="http://testserver")


def login(app, restaurant, name, password=PW):
    c = web(app)
    r = c.post("/api/login", json={"restaurant": restaurant, "name": name, "password": password})
    assert r.status_code == 200, r.text
    return c


def order(client, token, lines=None):
    """Un client scanne une carte et commande ; renvoie l'identifiant de commande."""
    assert client.get(f"/c/{token}").status_code == 200
    r = client.post("/api/orders", json=lines or ONE)
    assert r.status_code == 200, r.text
    return r.json()["order_id"]


# --- Fonctionnement d'un restaurant ------------------------------------------

def test_unpaid_order_never_reaches_kitchen(app):
    c, chef = web(app), login(app, "mama", "chef")
    oid = order(c, "tok-mama", {"lines": [{"item_id": 1, "qty": 2}]})
    assert c.get(f"/api/orders/{oid}").json()["total"] == 7000
    assert chef.get("/api/kitchen").json() == []  # rien ne passe sans paiement
    assert chef.post(f"/api/kitchen/{oid}/next").status_code == 400


def test_paid_order_flows_through_kitchen(app):
    c, chef = web(app), login(app, "mama", "chef")
    oid = order(c, "tok-mama", {"lines": [{"item_id": 1, "qty": 2}, {"item_id": 4, "qty": 1}]})
    assert c.post(f"/api/dev/pay/{oid}").json()["ok"]
    k = chef.get("/api/kitchen").json()
    assert k[0]["card_number"] == 7 and len(k[0]["lines"]) == 2
    for expected in ("en_preparation", "prete", "servie"):
        assert chef.post(f"/api/kitchen/{oid}/next").json()["status"] == expected
    assert chef.get("/api/kitchen").json() == []


def test_two_phones_each_see_only_their_own_orders(app):
    a, b = web(app), web(app)
    oa, ob = order(a, "tok-mama"), order(b, "tok-mama")
    assert a.get(f"/api/orders/{oa}").status_code == 200
    assert a.get(f"/api/orders/{ob}").status_code == 404


def test_order_requires_a_scan_first(app):
    assert web(app).post("/api/orders", json=ONE).status_code == 401
    assert web(app).get("/c/inconnu").status_code == 404
    assert web(app).get("/api/menu").status_code == 401


def test_webhook_requires_valid_signature(app):
    c = web(app)
    oid = order(c, "tok-mama")
    body = json.dumps({"order_id": oid, "status": "success"}).encode()
    assert c.post("/api/payments/webhook", content=body, headers={"X-Signature": "faux"}).status_code == 401
    sig = hmac.new(b"dev-payment-secret", body, hashlib.sha256).hexdigest()
    assert c.post("/api/payments/webhook", content=body, headers={"X-Signature": sig}).json()["ok"]
    assert c.get(f"/api/orders/{oid}").json()["status"] == "payee"


def test_cash_payment_remembers_the_cashier(app):
    c, awa, patron = web(app), login(app, "mama", "awa"), login(app, "mama", "patron")
    o1 = order(c, "tok-mama", {"lines": [{"item_id": 1, "qty": 2}]})
    assert awa.get("/api/cashier/pending").json()[0]["total"] == 7000
    assert awa.post(f"/api/cashier/{o1}/cash").json()["status"] == "payee"
    assert awa.post(f"/api/cashier/{o1}/cash").status_code == 400  # pas deux fois
    d = patron.get("/api/dashboard").json()
    assert d["by_method"]["cash"] == 7000 and d["cash_by_cashier"][0]["name"] == "awa"


def test_dashboard_counts_only_paid_orders(app):
    c, patron = web(app), login(app, "mama", "patron")
    o = order(c, "tok-mama", {"lines": [{"item_id": 1, "qty": 2}]})
    c.post("/api/orders", json=ONE)  # jamais payée
    c.post(f"/api/dev/pay/{o}")
    d = patron.get("/api/dashboard").json()
    assert d["revenue"] == 7000 and d["orders"] == 1 and d["pending"] == 1


# --- Rôles, comptes -----------------------------------------------------------

def test_roles_enforced(app):
    anon, awa, chef = web(app), login(app, "mama", "awa"), login(app, "mama", "chef")
    assert anon.get("/api/kitchen").status_code == 401
    assert awa.get("/api/kitchen").status_code == 403
    assert chef.get("/api/cashier/pending").status_code == 403
    for path in ("/api/dashboard", "/api/users", "/api/menu/items", "/api/cards"):
        assert awa.get(path).status_code == 403
    patron = login(app, "mama", "patron")
    for path in ("/api/kitchen", "/api/cashier/pending", "/api/dashboard", "/api/users"):
        assert patron.get(path).status_code == 200


def test_bad_password_and_lockout(app):
    c = web(app)
    bad = {"restaurant": "mama", "name": "awa", "password": "faux"}
    assert c.post("/api/login", json=bad).status_code == 401
    assert c.post("/api/login", json={**bad, "name": "inconnu"}).status_code == 401
    for _ in range(4):
        c.post("/api/login", json=bad)
    assert c.post("/api/login", json={**bad, "password": PW}).status_code == 429


def test_patron_manages_accounts_and_sessions_are_cut(app):
    patron, awa = login(app, "mama", "patron"), login(app, "mama", "awa")
    uid = next(u["id"] for u in patron.get("/api/users").json() if u["name"] == "awa")
    assert awa.post(f"/api/users/{uid}/password", json={"password": "nouveau123"}).status_code == 403
    assert patron.post(f"/api/users/{uid}/password", json={"password": "nouveau123"}).status_code == 200
    assert awa.get("/api/me").status_code == 401
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "awa", "password": "nouveau123"}).status_code == 200
    patron.post(f"/api/users/{uid}/deactivate")
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "awa", "password": "nouveau123"}).status_code == 401
    assert patron.post(f"/api/users/{uid}/reactivate").status_code == 200
    me_id = next(u["id"] for u in patron.get("/api/users").json() if u["name"] == "patron")
    assert patron.post(f"/api/users/{me_id}/deactivate").status_code == 400
    assert patron.post("/api/users", json={"name": "x1", "role": "admin", "password": PW}).status_code == 400


def test_logout_ends_session(app):
    awa = login(app, "mama", "awa")
    assert awa.get("/api/me").json()["restaurant"]["slug"] == "mama"
    awa.post("/api/logout")
    assert awa.get("/api/me").status_code == 401


# --- ISOLATION entre restaurants (le plus important d'un SaaS) -----------------

def test_same_account_name_in_two_restaurants_and_slug_is_required(app):
    assert login(app, "mama", "awa").get("/api/me").json()["restaurant"]["slug"] == "mama"
    assert login(app, "bobo", "awa").get("/api/me").json()["restaurant"]["slug"] == "bobo"
    assert web(app).post("/api/login", json={"name": "awa", "password": PW}).status_code == 401
    assert web(app).post("/api/login", json={"restaurant": "bobo", "name": "koffi", "password": PW}).status_code == 200
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "koffi", "password": PW}).status_code == 401


def test_a_restaurant_never_sees_another_restaurants_orders(app):
    c = web(app)
    oid = order(c, "tok-mama")
    c.post(f"/api/dev/pay/{oid}")
    bobo_chef, bobo_patron = login(app, "bobo", "chef"), login(app, "bobo", "patron")
    assert bobo_chef.get("/api/kitchen").json() == []
    assert bobo_patron.get("/api/dashboard").json()["orders"] == 0
    assert bobo_chef.post(f"/api/kitchen/{oid}/next").status_code == 400  # id d'un autre restaurant
    assert login(app, "mama", "chef").get("/api/kitchen").json()[0]["card_number"] == 7


def test_a_cashier_cannot_cash_another_restaurants_order(app):
    oid = order(web(app), "tok-mama")
    assert login(app, "bobo", "awa").post(f"/api/cashier/{oid}/cash").status_code == 400
    assert login(app, "bobo", "awa").get("/api/cashier/pending").json() == []
    assert login(app, "mama", "awa").post(f"/api/cashier/{oid}/cash").status_code == 200


def test_a_patron_cannot_touch_another_restaurants_accounts_or_menu(app):
    mama, bobo = login(app, "mama", "patron"), login(app, "bobo", "patron")
    mama_awa = next(u["id"] for u in mama.get("/api/users").json() if u["name"] == "awa")
    assert {u["name"] for u in bobo.get("/api/users").json()} == {"patron", "awa", "chef", "koffi"}
    for path, body in ((f"/api/users/{mama_awa}/deactivate", {}), (f"/api/users/{mama_awa}/reactivate", {}),
                       (f"/api/users/{mama_awa}/password", {"password": "pirate123"})):
        assert bobo.post(path, json=body).status_code == 404
    assert login(app, "mama", "awa").get("/api/me").status_code == 200  # rien n'a bougé
    mama_item = mama.get("/api/menu/items").json()[0]["id"]
    assert bobo.patch(f"/api/menu/items/{mama_item}", json={"price": 1}).status_code == 404
    assert mama.get("/api/menu/items").json()[0]["price"] == 3500


def test_a_client_cannot_order_another_restaurants_dish(app):
    c = web(app)
    c.get("/c/tok-mama")
    bobo_item = login(app, "bobo", "patron").post("/api/menu/items", json={"name": "Secret", "price": 100}).json()["id"]
    r = c.post("/api/orders", json={"lines": [{"item_id": bobo_item, "qty": 1}]})
    assert r.status_code == 400
    names = [i["name"] for i in c.get("/api/menu").json()]
    assert "Secret" not in names and "Poulet braisé" in names


def test_cards_and_qr_are_scoped_to_the_restaurant(app):
    mama, bobo = login(app, "mama", "patron"), login(app, "bobo", "patron")
    assert mama.get("/api/cards").json() == [7]
    assert mama.post("/api/cards", json={"count": 3}).json() == [8, 9, 10]
    assert bobo.get("/api/cards").json() == [7]
    r = mama.get("/api/cards/7/qr.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"
    assert bobo.get("/api/cards/8/qr.png").status_code == 404  # carte de l'autre restaurant


# --- Menu --------------------------------------------------------------------

def test_patron_edits_the_menu(app):
    patron, c = login(app, "mama", "patron"), web(app)
    new = patron.post("/api/menu/items", json={"name": "Attiéké poisson", "price": 2500}).json()["id"]
    assert patron.patch(f"/api/menu/items/{new}", json={"price": 3000}).json()["price"] == 3000
    c.get("/c/tok-mama")
    assert "Attiéké poisson" in [i["name"] for i in c.get("/api/menu").json()]
    patron.patch(f"/api/menu/items/{new}", json={"available": False})
    assert "Attiéké poisson" not in [i["name"] for i in c.get("/api/menu").json()]
    assert c.post("/api/orders", json={"lines": [{"item_id": new, "qty": 1}]}).status_code == 400
    assert patron.post("/api/menu/items", json={"name": "Gratuit?", "price": -5}).status_code == 422


# --- Plateforme (administrateur) ----------------------------------------------

def test_admin_creates_a_restaurant_ready_to_use(app):
    root = login(app, None, "root")
    r = root.post("/api/admin/restaurants", json={"name": "Chez Ayaba", "slug": "chez-ayaba",
                  "patron_name": "ayaba", "patron_password": PW, "cards": 5, "demo_menu": True})
    assert r.status_code == 200 and r.json()["url"] == "/r/chez-ayaba/patron"
    assert root.post("/api/admin/restaurants", json={"name": "Autre", "slug": "chez-ayaba",
                     "patron_name": "x1", "patron_password": PW}).status_code == 409
    ayaba = login(app, "chez-ayaba", "ayaba")
    assert ayaba.get("/api/cards").json() == [1, 2, 3, 4, 5]
    assert len(ayaba.get("/api/menu/items").json()) == 4
    assert ayaba.get("/api/dashboard").json()["orders"] == 0  # restaurant neuf : aucune donnée des autres
    assert root.post("/api/admin/restaurants", json={"name": "Mauvais", "slug": "Pas Valide!",
                     "patron_name": "x1", "patron_password": PW}).status_code == 422


def test_admin_and_restaurant_staff_are_separated(app):
    root, patron = login(app, None, "root"), login(app, "mama", "patron")
    assert patron.get("/api/admin/restaurants").status_code == 403
    assert web(app).get("/api/admin/restaurants").status_code == 401
    for path in ("/api/kitchen", "/api/users", "/api/dashboard", "/api/menu/items"):
        assert root.get(path).status_code == 403  # l'admin n'a pas accès aux données d'un restaurant
    assert {r["slug"] for r in root.get("/api/admin/restaurants").json()} == {"mama", "bobo"}


def test_suspending_a_restaurant_cuts_staff_and_clients_only_there(app):
    root, mama_awa, bobo_awa = login(app, None, "root"), login(app, "mama", "awa"), login(app, "bobo", "awa")
    c = web(app)
    c.get("/c/tok-mama")
    mama_id = next(r["id"] for r in root.get("/api/admin/restaurants").json() if r["slug"] == "mama")
    assert root.post(f"/api/admin/restaurants/{mama_id}/suspend").status_code == 200
    assert mama_awa.get("/api/cashier/pending").status_code == 401   # session coupée aussitôt
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "awa", "password": PW}).status_code == 403
    assert web(app).get("/c/tok-mama").status_code == 403            # les clients aussi
    assert c.post("/api/orders", json=ONE).status_code == 403
    assert bobo_awa.get("/api/cashier/pending").status_code == 200   # les autres ne sont pas touchés
    assert root.post(f"/api/admin/restaurants/{mama_id}/activate").status_code == 200
    assert mama_awa.get("/api/cashier/pending").status_code == 200
    assert root.post("/api/admin/restaurants/999/suspend").status_code == 404


def test_pages_are_served(app):
    c = web(app)
    for page in ("cuisine", "caisse", "patron", "comptes", "menu", "cartes"):
        assert c.get(f"/r/mama/{page}").status_code == 200, page
    assert c.get("/r/mama/inconnue").status_code == 404
    assert c.get("/admin").status_code == 200


def test_many_simultaneous_requests_do_not_crash(app):
    """Plusieurs restaurants et clients en même temps (la page des cartes charge 20 images d'un coup)."""
    from concurrent.futures import ThreadPoolExecutor
    patron = login(app, "mama", "patron")
    patron.post("/api/cards", json={"count": 30})

    def hit(i):
        return patron.get(f"/api/cards/{i}/qr.png").status_code

    with ThreadPoolExecutor(16) as pool:
        codes = list(pool.map(hit, [7] * 20 + list(range(8, 38))))
    assert set(codes) == {200}
