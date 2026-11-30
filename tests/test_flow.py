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
ONE = {"lines": [{"item_id": 1, "qty": 1}], "payment": "cash"}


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


CLIENTS = {}  # identifiant de commande -> le téléphone du client qui l'a passée


def cash(cashier, oid):
    """Parcours complet en espèces : le caissier encaisse et lit le code, le client le tape sur son téléphone."""
    r = cashier.post(f"/api/cashier/{oid}/receive")
    if r.status_code != 200:
        return r
    return CLIENTS[oid].post(f"/api/orders/{oid}/confirm-cash", json={"code": r.json()["code"]})


def order(client, token, lines=None, pay="cash"):
    """Un client scanne une carte et commande ; renvoie l'identifiant de commande."""
    assert client.get(f"/c/{token}").status_code == 200
    r = client.post("/api/orders", json={**(lines or ONE), "payment": pay})
    assert r.status_code == 200, r.text
    CLIENTS[r.json()["order_id"]] = client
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
    assert cash(awa, o1).json()["status"] == "payee"
    assert cash(awa, o1).status_code == 400  # pas deux fois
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
    assert cash(login(app, "bobo", "awa"), oid).status_code == 404       # son code n'existe pas chez bobo
    assert login(app, "bobo", "awa").get("/api/cashier/pending").json() == []
    assert cash(login(app, "mama", "awa"), oid).status_code == 200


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
    r = c.post("/api/orders", json={"payment": "cash", "lines": [{"item_id": bobo_item, "qty": 1}]})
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
    assert c.post("/api/orders", json={"payment": "cash", "lines": [{"item_id": new, "qty": 1}]}).status_code == 400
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
    for page in ("cuisine", "caisse", "patron", "comptes", "menu", "cartes", "historique"):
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


# --- Historique -----------------------------------------------------------------

@pytest.fixture
def history_db(app, tmp_path):
    """Commandes payées à des dates fixes (UTC). Le Bénin est en UTC+1 : 23h30 UTC = 00h30 le lendemain."""
    conn = connect(str(tmp_path / "t.db"))
    awa = conn.execute("SELECT id FROM users WHERE restaurant_id=1 AND name='awa'").fetchone()[0]
    rows = [  # restaurant, total, méthode, caissier, paid_at (UTC)
        (1, 7000, "cash", awa, "2026-03-10 12:00:00"),
        (1, 3500, "mobile_money", None, "2026-03-10 13:00:00"),
        (1, 4000, "cash", awa, "2026-03-10 23:30:00"),      # = 11 mars 00h30 au Bénin
        (1, 1500, "mobile_money", None, "2026-03-11 09:00:00"),
        (2, 99999, "cash", None, "2026-03-10 12:00:00"),    # autre restaurant : ne doit jamais apparaître
    ]
    for rid, total, method, cashier, paid_at in rows:
        cur = conn.execute("INSERT INTO orders(restaurant_id, card_number, device_id, total, pay_choice, status, payment_method, cash_by, paid_at) "
                           "VALUES (?,7,'d',?,?,'servie',?,?,?)", (rid, total, "cash" if method == "cash" else "mobile_money", method, cashier, paid_at))
        conn.execute("INSERT INTO order_items(order_id,item_id,name,price,qty) VALUES (?,1,'Poulet braisé',?,1)", (cur.lastrowid, total))
    conn.execute("INSERT INTO orders(restaurant_id, card_number, device_id, total, pay_choice) VALUES (1,7,'d',500,'cash')")  # jamais payée
    conn.commit()
    return app


def test_history_groups_by_local_day_and_ignores_unpaid_and_other_restaurants(history_db):
    patron = login(history_db, "mama", "patron")
    h = patron.get("/api/history", params={"start": "2026-03-01", "end": "2026-03-31"}).json()
    assert [d["day"] for d in h["days"]] == ["2026-03-11", "2026-03-10"]      # du plus récent au plus ancien
    d10 = h["days"][1]
    assert (d10["orders"], d10["revenue"], d10["cash"], d10["mobile_money"]) == (2, 10500, 7000, 3500)
    d11 = h["days"][0]
    assert (d11["orders"], d11["revenue"]) == (2, 5500)                       # 23h30 UTC compté le 11 (heure du Bénin)
    assert h["totals"] == {"orders": 4, "revenue": 16000, "cash": 11000, "mobile_money": 5000}  # 99 999 F et 500 F absents
    assert d11["cash_by_cashier"] == [{"name": "awa", "orders": 1, "total": 4000}]
    assert h["top_items"][0]["name"] == "Poulet braisé"


def test_history_orders_detail_and_isolation(history_db):
    patron, bobo = login(history_db, "mama", "patron"), login(history_db, "bobo", "patron")
    day = patron.get("/api/history/orders", params={"day": "2026-03-10"}).json()
    assert [o["total"] for o in day] == [7000, 3500] and day[0]["cashier"] == "awa" and day[0]["lines"][0]["qty"] == 1
    assert [o["total"] for o in bobo.get("/api/history/orders", params={"day": "2026-03-10"}).json()] == [99999]
    assert bobo.get("/api/history", params={"start": "2026-03-01", "end": "2026-03-31"}).json()["totals"]["revenue"] == 99999


def test_history_validation_and_roles(history_db):
    patron, awa = login(history_db, "mama", "patron"), login(history_db, "mama", "awa")
    assert patron.get("/api/history", params={"start": "pas-une-date", "end": "2026-03-31"}).status_code == 400
    assert patron.get("/api/history", params={"start": "2026-03-31", "end": "2026-03-01"}).status_code == 400
    assert patron.get("/api/history", params={"start": "2025-01-01", "end": "2026-03-31"}).status_code == 400  # > 92 jours
    assert patron.get("/api/history/orders", params={"day": "31/03/2026"}).status_code == 400
    assert awa.get("/api/history", params={"start": "2026-03-01", "end": "2026-03-31"}).status_code == 403
    assert web(history_db).get("/api/history/orders", params={"day": "2026-03-10"}).status_code == 401


def test_a_refused_write_does_not_block_other_requests(app):
    """Un doublon (409) ne doit pas laisser de transaction ouverte qui bloque les autres écritures."""
    from concurrent.futures import ThreadPoolExecutor
    root, patron = login(app, None, "root"), login(app, "mama", "patron")
    dup = {"name": "Chez Mama", "slug": "mama", "patron_name": "x1", "patron_password": PW}
    for _ in range(12):
        assert root.post("/api/admin/restaurants", json=dup).status_code == 409
        assert patron.post("/api/users", json={"name": "awa", "role": "caissier", "password": PW}).status_code == 409

    def go(_):
        return web(app).post("/api/login", json={"restaurant": "mama", "name": "awa", "password": PW}).status_code

    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(go, range(24))) == {200}
    # un restaurant créé à moitié ne doit pas rester : le doublon n'a rien laissé derrière lui
    assert len(root.get("/api/admin/restaurants").json()) == 2


def test_two_cashiers_cannot_both_cash_the_same_order(app):
    """Le client va à n'importe quelle caisse : si deux caissiers valident la même commande,
    le second est refusé et sait qui l'a déjà encaissée."""
    awa, patron = login(app, "bobo", "awa"), login(app, "bobo", "patron")
    koffi = login(app, "bobo", "koffi")
    oid = order(web(app), "tok-bobo", {"lines": [{"item_id": 5, "qty": 1}]})  # plats de bobo : 5 à 8
    assert len(awa.get("/api/cashier/pending").json()) == len(koffi.get("/api/cashier/pending").json()) == 1  # même liste
    assert cash(koffi, oid).status_code == 200
    r = cash(awa, oid)
    assert r.status_code == 400 and r.json()["detail"] == "Déjà encaissée par koffi"
    assert awa.get("/api/cashier/pending").json() == []                 # disparue des deux listes
    d = patron.get("/api/dashboard").json()
    assert d["by_method"]["cash"] == 3500 and d["cash_by_cashier"] == [{"name": "koffi", "orders": 1, "total": 3500}]  # encaissée une seule fois


def test_patron_cashing_in_is_recorded_under_his_own_name(app):
    """Quand le patron encaisse à la place d'un caissier, c'est lui qui apparaît."""
    patron, c = login(app, "mama", "patron"), web(app)
    oid = order(c, "tok-mama", {"lines": [{"item_id": 1, "qty": 2}]})
    assert cash(patron, oid).json()["status"] == "payee"
    d = patron.get("/api/dashboard").json()
    assert d["cash_by_cashier"] == [{"name": "patron", "orders": 1, "total": 7000}]
    from datetime import date
    h = patron.get("/api/history/orders", params={"day": date.today().isoformat()}).json()
    assert [(o["cashier"], o["total"]) for o in h] == [("patron", 7000)]


# --- Espèces : le caissier encaisse, donne un code, le client le tape -------------------------------

def test_cashier_only_sees_orders_where_the_client_chose_cash(app):
    awa, c1, c2 = login(app, "mama", "awa"), web(app), web(app)
    cash_order = order(c1, "tok-mama", pay="cash")
    momo_order = order(c2, "tok-mama", pay="mobile_money")
    assert [o["id"] for o in awa.get("/api/cashier/pending").json()] == [cash_order]   # l'autre est invisible
    r = awa.post(f"/api/cashier/{momo_order}/receive")                                   # et ne peut pas être encaissée en cash
    assert r.status_code == 400 and "Mobile Money" in r.json()["detail"]
    assert c2.get(f"/api/orders/{momo_order}").json()["status"] == "en_attente_paiement"
    assert cash(awa, cash_order).status_code == 200


def test_cash_flow_cashier_gives_the_code_client_types_it_and_kitchen_gets_the_order(app):
    from app.main import CODE_ALPHABET
    awa, chef, patron, c = login(app, "mama", "awa"), login(app, "mama", "chef"), login(app, "mama", "patron"), web(app)
    oid = order(c, "tok-mama", {"lines": [{"item_id": 1, "qty": 2}]})
    row = awa.get("/api/cashier/pending").json()[0]
    assert row["total"] == 7000 and row["code"] is None and row["received_by"] is None   # pas de code avant l'encaissement
    assert c.get(f"/api/orders/{oid}").json()["cash_received"] is False
    early = c.post(f"/api/orders/{oid}/confirm-cash", json={"code": "ABCD"})              # le client ne peut pas se servir seul
    assert early.status_code == 400 and "pas encore encaissé" in early.json()["detail"]

    got = awa.post(f"/api/cashier/{oid}/receive").json()                                  # le caissier prend les espèces
    code = got["code"]
    assert got["total"] == 7000 and len(code) == 4 and set(code) <= set(CODE_ALPHABET)
    row = awa.get("/api/cashier/pending").json()[0]
    assert row["code"] == code and row["received_by"] == "awa"                           # visible pour qu'il le communique
    assert c.get(f"/api/orders/{oid}").json()["cash_received"] is True                    # la zone de saisie du client s'active
    assert chef.get("/api/kitchen").json() == []                                          # toujours rien en cuisine

    bad = c.post(f"/api/orders/{oid}/confirm-cash", json={"code": "ZZZZ"})
    assert bad.status_code == 400 and "Code incorrect" in bad.json()["detail"]
    typed = " " + code[:2].lower() + "-" + code[2:].lower() + " "                          # minuscules, espace, tiret : toléré
    assert c.post(f"/api/orders/{oid}/confirm-cash", json={"code": typed}).json()["status"] == "payee"
    assert len(chef.get("/api/kitchen").json()) == 1                                      # c'est la saisie qui déclenche la cuisine
    after = c.get(f"/api/orders/{oid}").json()
    assert after["status"] == "payee" and after["cash_received"] is False
    assert awa.get("/api/cashier/pending").json() == []
    d = patron.get("/api/dashboard").json()
    assert d["cash_by_cashier"] == [{"name": "awa", "orders": 1, "total": 7000}]          # crédité au caissier, pas au client


def test_wrong_codes_lock_the_order_until_the_cashier_gives_a_new_one(app):
    awa, c = login(app, "mama", "awa"), web(app)
    oid = order(c, "tok-mama")
    code = awa.post(f"/api/cashier/{oid}/receive").json()["code"]
    for _ in range(5):
        assert c.post(f"/api/orders/{oid}/confirm-cash", json={"code": "AAAA" if code != "AAAA" else "BBBB"}).status_code == 400
    assert c.post(f"/api/orders/{oid}/confirm-cash", json={"code": code}).status_code == 429   # même le bon code : bloqué
    fresh = awa.post(f"/api/cashier/{oid}/new-code").json()["code"]
    assert c.post(f"/api/orders/{oid}/confirm-cash", json={"code": fresh}).status_code == 200
    assert awa.post(f"/api/cashier/{oid}/new-code").status_code == 400                      # plus de code une fois payée


def test_only_the_first_cashier_is_credited_and_the_second_is_told(app):
    awa, koffi, patron, c = (login(app, "bobo", "awa"), login(app, "bobo", "koffi"),
                             login(app, "bobo", "patron"), web(app))
    oid = order(c, "tok-bobo", {"lines": [{"item_id": 5, "qty": 1}]})                    # plats de bobo : 5 à 8
    assert len(awa.get("/api/cashier/pending").json()) == len(koffi.get("/api/cashier/pending").json()) == 1
    code = koffi.post(f"/api/cashier/{oid}/receive").json()["code"]
    r = awa.post(f"/api/cashier/{oid}/receive")
    assert r.status_code == 400 and r.json()["detail"] == "Déjà encaissée par koffi"
    assert awa.get("/api/cashier/pending").json()[0]["received_by"] == "koffi"            # awa voit qui l'a prise
    assert c.post(f"/api/orders/{oid}/confirm-cash", json={"code": code}).status_code == 200
    d = patron.get("/api/dashboard").json()
    assert d["by_method"]["cash"] == 3500 and d["cash_by_cashier"] == [{"name": "koffi", "orders": 1, "total": 3500}]
    assert awa.post(f"/api/cashier/{oid}/receive").json()["detail"] == "Déjà encaissée par koffi"  # même après le paiement


def test_codes_are_unique_among_waiting_orders(app):
    from app.main import CODE_ALPHABET
    awa = login(app, "mama", "awa")
    ids = [order(web(app), "tok-mama") for _ in range(40)]
    codes = [awa.post(f"/api/cashier/{i}/receive").json()["code"] for i in ids]
    assert len(set(codes)) == 40 and all(set(x) <= set(CODE_ALPHABET) for x in codes)
    assert not set("01OIL") & set(CODE_ALPHABET)                                          # pas de caractères qu'on confond


def test_a_code_only_works_for_its_own_order_phone_and_restaurant(app):
    awa, bobo_awa = login(app, "mama", "awa"), login(app, "bobo", "awa")
    a, b = web(app), web(app)
    oa, ob = order(a, "tok-mama"), order(b, "tok-mama")
    code_a = awa.post(f"/api/cashier/{oa}/receive").json()["code"]
    assert b.post(f"/api/orders/{oa}/confirm-cash", json={"code": code_a}).status_code == 404   # pas le téléphone de ce client
    assert b.post(f"/api/orders/{ob}/confirm-cash", json={"code": code_a}).status_code == 400   # ni la commande d'un autre
    assert bobo_awa.post(f"/api/cashier/{ob}/receive").status_code == 404                       # ni un autre restaurant
    assert a.post(f"/api/orders/{oa}/confirm-cash", json={"code": code_a}).status_code == 200


def test_only_cashiers_take_the_money(app):
    oid = order(web(app), "tok-mama")
    assert login(app, "mama", "chef").post(f"/api/cashier/{oid}/receive").status_code == 403
    assert web(app).post(f"/api/cashier/{oid}/receive").status_code == 401
    assert login(app, "mama", "patron").post(f"/api/cashier/{oid}/receive").status_code == 200   # le patron dépanne


def test_mobile_money_order_is_paid_by_the_operator_and_reaches_the_kitchen(app):
    c, chef = web(app), login(app, "mama", "chef")
    oid = order(c, "tok-mama", pay="mobile_money")
    assert chef.get("/api/kitchen").json() == []
    body = json.dumps({"order_id": oid, "status": "success"}).encode()
    sig = hmac.new(b"dev-payment-secret", body, hashlib.sha256).hexdigest()
    assert c.post("/api/payments/webhook", content=body, headers={"X-Signature": sig}).json()["ok"]
    assert len(chef.get("/api/kitchen").json()) == 1


def test_client_can_switch_payment_method_until_the_cashier_has_the_money(app):
    awa, c, other = login(app, "mama", "awa"), web(app), web(app)
    oid = order(c, "tok-mama", pay="mobile_money")          # ex. le réseau Mobile Money ne répond pas
    assert awa.get("/api/cashier/pending").json() == []
    assert c.post(f"/api/orders/{oid}/payment", json={"payment": "cash"}).json()["payment"] == "cash"
    assert [o["id"] for o in awa.get("/api/cashier/pending").json()] == [oid]            # il apparaît à la caisse
    other.get("/c/tok-mama")
    assert other.post(f"/api/orders/{oid}/payment", json={"payment": "mobile_money"}).status_code == 404  # pas celui d'un autre
    awa.post(f"/api/cashier/{oid}/receive")
    assert c.post(f"/api/orders/{oid}/payment", json={"payment": "mobile_money"}).status_code == 404       # l'argent est pris : plus de retour
    assert c.get(f"/api/orders/{oid}").json()["payment"] == "cash"


def test_payment_choice_is_required_and_validated(app):
    c = web(app)
    c.get("/c/tok-mama")
    assert c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 1}]}).status_code == 422        # obligatoire
    assert c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 1}], "payment": "bitcoin"}).status_code == 422


def test_nothing_is_credited_to_the_cashier_until_the_client_has_typed_the_code(app):
    """L'encaissement n'est mis au compte du caissier que lorsque la commande est partie en cuisine,
    c'est-à-dire quand le client a validé le code que le caissier lui a remis."""
    awa, chef, patron, c = login(app, "mama", "awa"), login(app, "mama", "chef"), login(app, "mama", "patron"), web(app)
    oid = order(c, "tok-mama", {"lines": [{"item_id": 1, "qty": 2}]})              # 7 000 F
    code = awa.post(f"/api/cashier/{oid}/receive").json()["code"]                  # le caissier a pris l'argent et donné le code
    d = patron.get("/api/dashboard").json()
    assert d["cash_by_cashier"] == [] and d["revenue"] == 0 and d["orders"] == 0   # pas encore au compte du caissier
    assert d["pending"] == 1 and chef.get("/api/kitchen").json() == []             # ni en cuisine
    day = __import__("datetime").date.today().isoformat()
    assert patron.get("/api/history/orders", params={"day": day}).json() == []     # ni dans l'historique
    assert c.post(f"/api/orders/{oid}/confirm-cash", json={"code": code}).status_code == 200   # le client valide son code
    assert len(chef.get("/api/kitchen").json()) == 1                               # la commande part en cuisine
    d = patron.get("/api/dashboard").json()
    assert d["cash_by_cashier"] == [{"name": "awa", "orders": 1, "total": 7000}]  # et seulement maintenant, c'est crédité
    assert patron.get("/api/history/orders", params={"day": day}).json()[0]["cashier"] == "awa"


# --- Encaissement par erreur : annulation ----------------------------------------------------

def test_a_mistaken_encaisser_can_be_undone_before_the_client_types_the_code(app):
    awa, koffi, patron, c = (login(app, "bobo", "awa"), login(app, "bobo", "koffi"),
                             login(app, "bobo", "patron"), web(app))
    oid = order(c, "tok-bobo", {"lines": [{"item_id": 5, "qty": 1}]})
    old = awa.post(f"/api/cashier/{oid}/receive").json()["code"]                   # clic par erreur
    assert awa.get("/api/cashier/pending").json()[0]["can_undo"] is True            # il voit le bouton d'annulation
    assert koffi.get("/api/cashier/pending").json()[0]["can_undo"] is False         # pas un collègue
    assert koffi.post(f"/api/cashier/{oid}/undo-receive").status_code == 403
    assert awa.post(f"/api/cashier/{oid}/undo-receive").json()["status"] == "en_attente_paiement"
    row = awa.get("/api/cashier/pending").json()[0]
    assert row["code"] is None and row["received_by"] is None and row["can_undo"] is False   # redevenue « à encaisser »
    assert c.get(f"/api/orders/{oid}").json()["cash_received"] is False
    assert c.post(f"/api/orders/{oid}/confirm-cash", json={"code": old}).status_code == 400  # l'ancien code ne sert plus
    assert awa.post(f"/api/cashier/{oid}/undo-receive").status_code == 400                    # rien à annuler
    # le client peut de nouveau changer d'avis, et un collègue peut reprendre la commande
    assert c.post(f"/api/orders/{oid}/payment", json={"payment": "mobile_money"}).status_code == 200
    c.post(f"/api/orders/{oid}/payment", json={"payment": "cash"})
    assert cash(koffi, oid).status_code == 200
    assert patron.get("/api/dashboard").json()["cash_by_cashier"] == [{"name": "koffi", "orders": 1, "total": 3500}]


def test_undo_is_impossible_once_the_order_went_to_the_kitchen_and_patron_can_undo(app):
    awa, patron, chef, c = login(app, "mama", "awa"), login(app, "mama", "patron"), login(app, "mama", "chef"), web(app)
    oid = order(c, "tok-mama")
    awa.post(f"/api/cashier/{oid}/receive")
    assert patron.get("/api/cashier/pending").json()[0]["can_undo"] is True          # le patron peut aussi annuler
    assert patron.post(f"/api/cashier/{oid}/undo-receive").status_code == 200
    assert cash(awa, oid).status_code == 200                                           # parcours complet, cette fois sans erreur
    assert awa.post(f"/api/cashier/{oid}/undo-receive").status_code == 400             # trop tard : déjà en cuisine
    assert len(chef.get("/api/kitchen").json()) == 1                                   # et la cuisine n'a rien perdu
    assert login(app, "bobo", "awa").post(f"/api/cashier/{oid}/undo-receive").status_code == 404   # un autre restaurant : rien


# --- Côté client : page, mes commandes, annulation, limites, expiration ------------------------------

def test_scanning_opens_the_client_page_and_sets_cookies(app):
    c = web(app)
    r = c.get("/c/tok-mama")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"] and "client.js" in r.text
    assert r.headers["cache-control"] == "no-store"
    assert "sid" in c.cookies and "card" in c.cookies
    sid = c.cookies["sid"]
    c.get("/c/tok-mama")
    assert c.cookies["sid"] == sid                                      # le même téléphone garde son identité
    bad = web(app).get("/c/inconnu")
    assert bad.status_code == 404 and "text/html" in bad.headers["content-type"] and "QR code inconnu" in bad.text


def test_client_session_gives_restaurant_card_and_options(app):
    c = web(app)
    assert c.get("/api/client/session").status_code == 401
    c.get("/c/tok-bobo")
    assert c.get("/api/client/session").json() == {"restaurant": "Bobo", "card": 7, "mobile_money": True, "simulation": True}


def test_my_orders_lists_only_this_phones_orders_with_their_lines(app):
    a, b, awa = web(app), web(app), login(app, "mama", "awa")
    oa = order(a, "tok-mama", {"lines": [{"item_id": 1, "qty": 2}, {"item_id": 4, "qty": 1}]})
    ob = order(b, "tok-mama", pay="mobile_money")
    mine = a.get("/api/my-orders").json()
    assert [o["id"] for o in mine] == [oa] and b.get("/api/my-orders").json()[0]["id"] == ob   # jamais celles d'un autre
    o = mine[0]
    assert o["total"] == 7500 and o["card_number"] == 7 and o["payment"] == "cash"
    assert [(l["name"], l["qty"], l["price"]) for l in o["lines"]] == [("Poulet braisé", 2, 3500), ("Jus de bissap", 1, 500)]
    assert (o["cash_received"], o["can_cancel"]) == (False, True)
    awa.post(f"/api/cashier/{oa}/receive")
    o = a.get("/api/my-orders").json()[0]
    assert (o["cash_received"], o["can_cancel"]) == (True, False)       # la saisie du code s'active, l'annulation se ferme
    assert web(app).get("/api/my-orders").json() == []                  # un téléphone sans commande : liste vide


def test_my_orders_only_shows_the_current_visit(app):
    from app.db import connect
    c = web(app)
    oid = order(c, "tok-mama")
    db = connect(app.state.db_path)
    db.execute("UPDATE orders SET created_at = datetime('now', '-13 hours') WHERE id = ?", (oid,)); db.commit()
    assert c.get("/api/my-orders").json() == []


def test_client_can_cancel_until_the_cashier_has_the_money(app):
    awa, c, other = login(app, "mama", "awa"), web(app), web(app)
    oid = order(c, "tok-mama")
    other.get("/c/tok-mama")
    assert other.post(f"/api/orders/{oid}/cancel").status_code == 400                # pas la commande d'un autre
    assert c.post(f"/api/orders/{oid}/cancel").json()["cancelled"] is True
    assert c.get("/api/my-orders").json() == [] and awa.get("/api/cashier/pending").json() == []
    assert c.post(f"/api/orders/{oid}/cancel").status_code == 400                    # déjà partie
    kept = order(c, "tok-mama")
    code = awa.post(f"/api/cashier/{kept}/receive").json()["code"]
    r = c.post(f"/api/orders/{kept}/cancel")                                          # l'argent est pris : plus d'annulation
    assert r.status_code == 400 and "déjà encaissée" in r.json()["detail"]
    assert c.post(f"/api/orders/{kept}/confirm-cash", json={"code": code}).status_code == 200
    assert c.post(f"/api/orders/{kept}/cancel").status_code == 400                    # ni une commande payée


def test_a_phone_cannot_pile_up_unpaid_orders_and_cancelling_frees_the_slot(app):
    c = web(app)
    ids = [order(c, "tok-mama") for _ in range(3)]
    r = c.post("/api/orders", json=ONE)
    assert r.status_code == 429 and "3 commandes à payer" in r.json()["detail"]
    c.post(f"/api/orders/{ids[0]}/cancel")
    assert c.post("/api/orders", json=ONE).status_code == 200
    other = web(app)
    assert order(other, "tok-mama")                                                   # le plafond est par téléphone


def test_orders_in_a_burst_are_slowed_down(app):
    c = web(app)
    c.get("/c/tok-mama")
    for _ in range(10):                                                               # payées : le plafond des impayées ne joue pas
        oid = c.post("/api/orders", json=ONE).json()["order_id"]
        c.post(f"/api/dev/pay/{oid}")
    r = c.post("/api/orders", json=ONE)
    assert r.status_code == 429 and "Patientez" in r.json()["detail"]


def test_orders_never_paid_disappear_but_money_already_taken_is_kept(app):
    from app.db import connect
    awa, c = login(app, "mama", "awa"), web(app)
    lost, taken = order(c, "tok-mama"), order(c, "tok-mama")
    awa.post(f"/api/cashier/{taken}/receive")
    db = connect(app.state.db_path)
    db.execute("UPDATE orders SET created_at = datetime('now', '-7 hours') WHERE id IN (?, ?)", (lost, taken)); db.commit()
    assert [o["id"] for o in awa.get("/api/cashier/pending").json()] == [taken]       # l'abandonnée a disparu, l'encaissée reste
    assert db.execute("SELECT COUNT(*) FROM order_items WHERE order_id = ?", (lost,)).fetchone()[0] == 0
    assert [o["id"] for o in c.get("/api/my-orders").json()] == [taken]


def _fresh_app(tmp_path, monkeypatch, **env):
    from app.db import connect
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    app = create_app(str(tmp_path / "x.db"))
    db = connect(app.state.db_path)
    db.execute("INSERT INTO restaurants(id, slug, name) VALUES (1,'mama','Mama')")
    db.execute("INSERT INTO cards(restaurant_id, number, token) VALUES (1,7,'tok')")
    db.execute("INSERT INTO menu_items(restaurant_id, name, price) VALUES (1,'Poulet',3500)")
    db.commit()
    return app


def test_mobile_money_is_not_offered_until_it_is_really_connected(tmp_path, monkeypatch):
    app = _fresh_app(tmp_path, monkeypatch, ENV="prod")                               # en production : pas de Mobile Money simulé
    c = TestClient(app, base_url="https://testserver")                                # (les cookies Secure ne circulent qu'en HTTPS)
    c.get("/c/tok")
    assert c.get("/api/client/session").json()["mobile_money"] is False
    assert c.get("/api/client/session").json()["simulation"] is False
    r = c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 1}], "payment": "mobile_money"})
    assert r.status_code == 400 and "pas encore disponible" in r.json()["detail"]
    oid = c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 1}], "payment": "cash"}).json()["order_id"]
    assert c.post(f"/api/orders/{oid}/payment", json={"payment": "mobile_money"}).status_code == 400
    assert c.post(f"/api/dev/pay/{oid}").status_code == 404                           # la route de test n'existe pas en production


def test_cookies_are_secure_in_production(tmp_path, monkeypatch):
    app = _fresh_app(tmp_path, monkeypatch, ENV="prod")
    headers = web(app).get("/c/tok").headers.get_list("set-cookie")
    assert len(headers) == 2 and all("Secure" in h and "HttpOnly" in h for h in headers)
