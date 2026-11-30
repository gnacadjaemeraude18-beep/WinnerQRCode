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

PW = "Tr0is-Chats-Bleus"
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
    sess = c.get("/api/client/session").json()
    assert (sess["restaurant"], sess["card"], sess["mobile_money"], sess["simulation"]) == ("Bobo", 7, True, True)
    assert sess["logo"] is None and sess["service_mode"] == "table" and sess["theme"]["base"] == "#0e8a5f"   # valeurs par défaut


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
    app = _fresh_app(tmp_path, monkeypatch, ENV="prod", BASE_URL="https://testserver")   # en production : pas de Mobile Money simulé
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
    app = _fresh_app(tmp_path, monkeypatch, ENV="prod", BASE_URL="https://testserver")
    headers = web(app).get("/c/tok").headers.get_list("set-cookie")
    assert len(headers) == 2 and all("Secure" in h and "HttpOnly" in h for h in headers)


# --- Identité du restaurant : logo, couleur automatique, mode de service ------------------------------

def _img(fmt="PNG", size=(200, 200), bg=(255, 255, 255), shape=None, mode="RGB"):
    """Une image de test : fond uni et, si demandé, un rectangle de couleur au centre."""
    import io
    from PIL import Image, ImageDraw
    im = Image.new(mode, size, bg)
    if shape:
        w, h = size
        ImageDraw.Draw(im).rectangle((w // 4, h // 4, 3 * w // 4, 3 * h // 4), fill=shape)
    buf = io.BytesIO()
    im.save(buf, fmt)
    return buf.getvalue()


def _upload(client, path, data):
    return client.post(path, content=data, headers={"Content-Type": "application/octet-stream"})


RED_LOGO = lambda: _img(shape=(210, 40, 40))


def test_theme_is_readable_whatever_the_color_the_restaurant_picks():
    import random
    from app.theme import make_theme, contrast, to_rgb, normalize_color
    random.seed(3)
    colors = ["#ffffff", "#000000", "#ffeb3b", "#fde047", "#ff0000", "#0e8a5f", "#1e3a8a", "#d1d5db", "#777777", "#49af5b"]
    colors += ["#%06x" % random.randrange(1 << 24) for _ in range(1500)]
    for c in colors:
        t = make_theme(c)
        for mode, surface in (("light", (255, 255, 255)), ("dark", (23, 33, 28))):
            a, soft, fg = (to_rgb(t[mode][k]) for k in ("accent", "accent_soft", "accent_fg"))
            assert contrast(a, surface) >= 4.5 and contrast(a, soft) >= 4.5 and contrast(a, fg) >= 4.5, (c, mode)
    assert make_theme(None)["base"] == "#0e8a5f"
    assert normalize_color(" #0A5 ") == "#00aa55" and normalize_color("#1E3A8A") == "#1e3a8a"
    for bad in ("rouge", "#12345", "#gggggg", "", "0e8a5f"):
        with pytest.raises(ValueError):
            normalize_color(bad)


def test_logo_gives_the_restaurant_its_color_automatically(app):
    patron, c = login(app, "mama", "patron"), web(app)
    before = patron.get("/api/restaurant").json()
    assert before["logo"] is None and before["color"] == "#0e8a5f" and before["color_is_auto"] is True
    ident = _upload(patron, "/api/restaurant/logo", RED_LOGO()).json()
    r, g, b = (int(ident["color"][i:i + 2], 16) for i in (1, 3, 5))
    assert ident["logo"].startswith("/media/logo/mama?v=1") and ident["color_is_auto"] is True
    assert r > 150 and g < 90 and b < 90                                            # la couleur du logo, pas le blanc du fond
    img = web(app).get(ident["logo"].split("?")[0])
    assert img.status_code == 200 and img.headers["content-type"] == "image/png" and img.content[:4] == b"\x89PNG"
    assert "immutable" in img.headers["cache-control"] and img.headers["x-content-type-options"] == "nosniff"
    c.get("/c/tok-mama")                                                           # le client voit le même logo et la même couleur
    sess = c.get("/api/client/session").json()
    assert sess["logo"] == ident["logo"] and sess["theme"]["base"] == ident["color"]
    assert patron.get("/api/me").json()["restaurant"]["logo"] == ident["logo"]    # et les pages du personnel aussi
    assert _upload(patron, "/api/restaurant/logo", _img(shape=(30, 60, 200))).json()["logo"].endswith("?v=2")   # nouveau logo = nouvelle version
    back = patron.delete("/api/restaurant/logo").json()
    assert back["logo"] is None and back["color"] == "#0e8a5f"
    assert web(app).get("/media/logo/mama").status_code == 404


def test_the_logo_is_rebuilt_not_stored_as_sent(app):
    import io
    from PIL import Image
    patron = login(app, "mama", "patron")
    ident = _upload(patron, "/api/restaurant/logo", _img("JPEG", size=(2400, 1800), shape=(10, 120, 60))).json()
    out = Image.open(io.BytesIO(web(app).get(ident["logo"].split("?")[0]).content))
    assert out.format == "PNG" and max(out.size) == 512                            # redimensionné, ré-encodé
    assert _upload(patron, "/api/restaurant/logo", _img("WEBP", shape=(10, 120, 60))).status_code == 200  # WebP accepté


def test_dangerous_or_wrong_uploads_are_refused(app):
    patron = login(app, "mama", "patron")
    item = patron.post("/api/menu/items", json={"name": "Plat", "price": 100}).json()["id"]
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    for data in (svg, b"pas une image", b"", _img("GIF", shape=(1, 2, 3)), b"\x89PNG\r\n\x1a\n" + b"x" * 50):
        for path in ("/api/restaurant/logo", f"/api/menu/items/{item}/photo"):
            assert _upload(patron, path, data).status_code == 400, (data[:12], path)
    assert _upload(patron, "/api/restaurant/logo", b"\xff\xd8\xff" + b"0" * 5_100_000).status_code == 400   # plus de 5 Mo
    assert patron.post("/api/restaurant/logo", content=b"0" * 6_100_000).status_code == 413                  # annoncé trop gros d'emblée
    from PIL import Image
    import io
    bomb = io.BytesIO()
    Image.new("1", (9000, 9000)).save(bomb, "PNG")                                 # petit fichier, énorme une fois ouvert
    assert _upload(patron, "/api/restaurant/logo", bomb.getvalue()).status_code == 400
    assert patron.get("/api/restaurant").json()["logo"] is None                    # rien n'a été enregistré


def test_patron_can_override_the_color_and_go_back_to_automatic(app):
    patron = login(app, "mama", "patron")
    _upload(patron, "/api/restaurant/logo", RED_LOGO())
    chosen = patron.put("/api/restaurant", json={"brand_color": "#1E3A8A"}).json()
    assert chosen["color"] == "#1e3a8a" and chosen["color_is_auto"] is False and chosen["theme"]["base"] == "#1e3a8a"
    assert patron.put("/api/restaurant", json={"brand_color": "#0A5"}).json()["color"] == "#00aa55"   # forme courte acceptée
    assert patron.put("/api/restaurant", json={"brand_color": "rouge"}).status_code == 400
    assert patron.put("/api/restaurant", json={"name": "Chez Ayaba"}).json()["color"] == "#00aa55"    # un autre réglage ne touche pas la couleur
    auto = patron.put("/api/restaurant", json={"brand_color": None}).json()
    assert auto["color_is_auto"] is True and auto["color"] == auto["logo_color"]                       # retour à la couleur du logo
    assert patron.get("/api/restaurant").json()["name"] == "Chez Ayaba"


def test_service_mode_table_or_counter(app):
    patron, c = login(app, "mama", "patron"), web(app)
    assert patron.get("/api/restaurant").json()["service_mode"] == "table"
    assert patron.put("/api/restaurant", json={"service_mode": "comptoir"}).json()["service_mode"] == "comptoir"
    c.get("/c/tok-mama")
    assert c.get("/api/client/session").json()["service_mode"] == "comptoir"
    assert patron.put("/api/restaurant", json={"service_mode": "drive"}).status_code == 422
    assert patron.put("/api/restaurant", json={"name": "x"}).status_code == 422                     # nom trop court


def test_identity_settings_are_private_to_each_restaurant_and_to_the_patron(app):
    mama, bobo, awa = login(app, "mama", "patron"), login(app, "bobo", "patron"), login(app, "mama", "awa")
    _upload(mama, "/api/restaurant/logo", RED_LOGO())
    bobo.put("/api/restaurant", json={"service_mode": "comptoir", "brand_color": "#112233", "name": "Bobo Fast"})
    assert mama.get("/api/restaurant").json()["service_mode"] == "table" and mama.get("/api/restaurant").json()["name"] == "Mama"
    assert bobo.get("/api/restaurant").json()["logo"] is None                       # le logo de mama n'est pas à bobo
    for call in (lambda: awa.get("/api/restaurant"), lambda: awa.put("/api/restaurant", json={"name": "Pirate"}),
                 lambda: _upload(awa, "/api/restaurant/logo", RED_LOGO()), lambda: awa.delete("/api/restaurant/logo"),
                 lambda: awa.get("/api/theme", params={"color": "#112233"})):
        assert call().status_code == 403
    assert web(app).put("/api/restaurant", json={"name": "Pirate"}).status_code == 401
    assert login(app, "mama", "chef").get("/api/restaurant").status_code == 403


def test_theme_preview_uses_the_same_calculation_as_the_client(app):
    patron = login(app, "mama", "patron")
    t = patron.get("/api/theme", params={"color": "#ffeb3b"}).json()
    from app.theme import make_theme
    assert t == make_theme("#ffeb3b") and t["light"]["accent"] != "#ffeb3b"        # le jaune pâle est assombri pour rester lisible
    assert patron.get("/api/theme", params={"color": "zzz"}).status_code == 400


# --- Menu : catégories, descriptions, photos -----------------------------------------------------------

def test_categories_group_the_clients_menu_in_the_order_chosen_by_the_patron(app):
    patron, c = login(app, "mama", "patron"), web(app)
    c.get("/c/tok-mama")
    only = c.get("/api/client/menu").json()["categories"]
    assert [g["name"] for g in only] == [None] and len(only[0]["items"]) == 4       # sans catégories : une seule liste
    burgers = patron.post("/api/menu/categories", json={"name": "Burgers"}).json()
    drinks = patron.post("/api/menu/categories", json={"name": "Boissons"}).json()
    items = {i["name"]: i["id"] for i in patron.get("/api/menu/items").json()}
    patron.patch(f"/api/menu/items/{items['Poulet braisé']}", json={"category_id": burgers["id"]})
    patron.patch(f"/api/menu/items/{items['Jus de bissap']}", json={"category_id": drinks["id"]})
    groups = c.get("/api/client/menu").json()["categories"]
    assert [(g["name"], [i["name"] for i in g["items"]]) for g in groups] == [
        ("Burgers", ["Poulet braisé"]), ("Boissons", ["Jus de bissap"]), ("Autres", ["Poisson braisé", "Alloco"])]
    assert patron.put("/api/menu/categories/order", json={"ids": [drinks["id"], burgers["id"]]}).status_code == 200
    assert [g["name"] for g in c.get("/api/client/menu").json()["categories"]][:2] == ["Boissons", "Burgers"]
    patron.patch(f"/api/menu/items/{items['Jus de bissap']}", json={"available": False})              # un plat retiré disparaît
    assert "Boissons" not in [g["name"] for g in c.get("/api/client/menu").json()["categories"]]       # et sa catégorie vide aussi
    assert patron.patch(f"/api/menu/items/{items['Poulet braisé']}", json={"category_id": None}).json()["category_id"] is None
    assert patron.delete(f"/api/menu/categories/{drinks['id']}").status_code == 200
    assert patron.get("/api/menu/items").json()[3]["category_id"] is None           # les plats ne sont pas supprimés avec leur catégorie
    assert patron.put("/api/menu/categories/order", json={"ids": [burgers["id"], burgers["id"]]}).status_code == 400
    assert patron.patch(f"/api/menu/categories/{burgers['id']}", json={"name": "Sandwichs"}).json()["name"] == "Sandwichs"


def test_categories_belong_to_one_restaurant(app):
    mama, bobo = login(app, "mama", "patron"), login(app, "bobo", "patron")
    cat = mama.post("/api/menu/categories", json={"name": "Secrète"}).json()["id"]
    assert bobo.get("/api/menu/categories").json() == []
    bobo_item = bobo.get("/api/menu/items").json()[0]["id"]
    assert bobo.patch(f"/api/menu/items/{bobo_item}", json={"category_id": cat}).status_code == 400      # pas la catégorie d'un autre
    assert bobo.post("/api/menu/items", json={"name": "X", "price": 1, "category_id": cat}).status_code == 400
    assert bobo.patch(f"/api/menu/categories/{cat}", json={"name": "Pirate"}).status_code == 404
    assert bobo.delete(f"/api/menu/categories/{cat}").status_code == 404
    assert mama.get("/api/menu/categories").json()[0]["name"] == "Secrète"
    assert login(app, "mama", "awa").post("/api/menu/categories", json={"name": "Z"}).status_code == 403
    assert bobo.put("/api/menu/categories/order", json={"ids": [cat]}).status_code == 400


def test_dishes_get_descriptions_and_photos(app):
    patron, c = login(app, "mama", "patron"), web(app)
    new = patron.post("/api/menu/items", json={"name": "Burger maison", "price": 3000, "description": "  Bœuf, cheddar, oignons  "}).json()
    assert new["description"] == "Bœuf, cheddar, oignons" and new["photo"] is None
    assert patron.post("/api/menu/items", json={"name": "Long", "price": 1, "description": "x" * 201}).status_code == 422
    with_photo = _upload(patron, f"/api/menu/items/{new['id']}/photo", _img("PNG", size=(1600, 1200), shape=(200, 120, 30), mode="RGBA")).json()
    assert with_photo["photo"] == f"/media/dish/{new['id']}?v=1"
    import io
    from PIL import Image
    pic = web(app).get(f"/media/dish/{new['id']}")
    assert pic.status_code == 200 and pic.headers["content-type"] == "image/jpeg"
    assert max(Image.open(io.BytesIO(pic.content)).size) == 900                      # redimensionnée, sans transparence
    c.get("/c/tok-mama")
    dish = next(i for g in c.get("/api/client/menu").json()["categories"] for i in g["items"] if i["id"] == new["id"])
    assert dish["photo"] == with_photo["photo"] and dish["description"] == "Bœuf, cheddar, oignons" and dish["price"] == 3000
    assert _upload(patron, f"/api/menu/items/{new['id']}/photo", _img("PNG", shape=(1, 2, 3))).json()["photo"].endswith("?v=2")
    assert patron.delete(f"/api/menu/items/{new['id']}/photo").status_code == 200
    assert web(app).get(f"/media/dish/{new['id']}").status_code == 404
    assert patron.patch(f"/api/menu/items/{new['id']}", json={"description": ""}).json()["description"] == ""


def test_a_patron_cannot_touch_another_restaurants_dish_photo(app):
    mama, bobo = login(app, "mama", "patron"), login(app, "bobo", "patron")
    mama_item = mama.get("/api/menu/items").json()[0]["id"]
    assert _upload(bobo, f"/api/menu/items/{mama_item}/photo", _img(shape=(5, 5, 5))).status_code == 404
    assert bobo.delete(f"/api/menu/items/{mama_item}/photo").status_code == 404
    assert _upload(login(app, "mama", "awa"), f"/api/menu/items/{mama_item}/photo", _img()).status_code == 403
    assert web(app).post(f"/api/menu/items/{mama_item}/photo", content=_img()).status_code == 401
    assert web(app).get(f"/media/dish/{mama_item}").status_code == 404              # aucune photo n'a été posée


def test_restaurant_page_is_served(app):
    assert web(app).get("/r/mama/restaurant").status_code == 200


# --- Page du propriétaire (administrateur de la plateforme) ------------------------------------------

def _set(app, sql, *args):
    from app.db import connect
    db = connect(app.state.db_path)
    db.execute(sql, args)
    db.commit()


def _paid_order(app, rid, days_ago, total=5000):
    _set(app, "INSERT INTO orders(restaurant_id, card_number, device_id, total, pay_choice, status, payment_method, paid_at) "
              "VALUES (?,7,'d',?,'cash','servie','cash', datetime('now', ?))", rid, total, f"-{days_ago} days")


def _day(offset):
    from datetime import date, timedelta
    return (date.today() + timedelta(days=offset)).isoformat()


def test_owner_overview_shows_activity_and_subscriptions_but_never_money(app):
    root = login(app, None, "root")
    _paid_order(app, 1, 2); _paid_order(app, 1, 10); _paid_order(app, 1, 40, total=99999)   # mama : 2 récentes, 1 ancienne
    _set(app, "UPDATE restaurants SET paid_until = ?, on_trial = 0 WHERE id = 1", _day(-3))   # mama : expiré depuis 3 jours
    _set(app, "UPDATE restaurants SET paid_until = ?, on_trial = 1 WHERE id = 2", _day(+4))    # bobo : essai, bientôt fini
    o = root.get("/api/admin/overview").json()
    assert o["restaurants"] == {"total": 2, "active": 2, "suspended": 0, "without_orders": 1}
    assert o["orders"] == {"last_7_days": 1, "last_30_days": 2}
    assert o["subscriptions"] == {"trial": 0, "active": 0, "expiring_soon": 1, "expired": 1, "none": 0}
    rows = o["restaurants_list"]
    assert [r["slug"] for r in rows] == ["mama", "bobo"]                                      # l'expiré passe en premier
    mama, bobo = rows
    assert mama["subscription"]["status"] == "expire" and mama["subscription"]["days_left"] == -3
    assert bobo["subscription"]["status"] == "bientot" and bobo["subscription"]["on_trial"] is True
    assert mama["orders_30d"] == 2 and mama["last_order_at"] is not None and bobo["last_order_at"] is None
    assert mama["users"] == 3 and bobo["users"] == 4
    text = json.dumps(o)                                                                       # l'activité, jamais l'argent
    assert "99999" not in text and "5000" not in text
    assert not {"total", "revenue", "amount"} & set(json.dumps(rows).replace('"', " ").replace(":", " ").split())


def test_owner_pages_and_routes_are_for_the_owner_only(app):
    root, patron, awa = login(app, None, "root"), login(app, "mama", "patron"), login(app, "mama", "awa")
    routes = [("get", "/api/admin/overview"), ("get", "/api/admin/restaurants/1"), ("get", "/api/admin/admins"),
              ("post", "/api/admin/restaurants/1/subscription"), ("post", "/api/admin/users/1/password"),
              ("post", "/api/admin/restaurants/1/patrons"), ("post", "/api/admin/admins"),
              ("post", "/api/admin/me/password"), ("post", "/api/admin/admins/1/deactivate")]
    for method, path in routes:
        assert getattr(web(app), method)(path).status_code == 401, path
        assert getattr(patron, method)(path).status_code == 403, path
        assert getattr(awa, method)(path).status_code == 403, path
    assert root.get("/api/admin/overview").status_code == 200


def test_restaurant_detail_gives_team_and_patrons_without_any_money(app):
    root = login(app, None, "root")
    _paid_order(app, 2, 1, total=77777)
    d = root.get("/api/admin/restaurants/2").json()
    assert d["slug"] == "bobo" and d["team"] == {"patron": 1, "caissier": 2, "cuisine": 1} and d["cards"] == 1 and d["menu_items"] == 4
    assert [p["name"] for p in d["patrons"]] == ["patron"] and d["orders_30d"] == 1
    assert "77777" not in json.dumps(d)
    assert root.get("/api/admin/restaurants/999").status_code == 404


def test_new_restaurants_start_with_a_free_trial(app):
    root = login(app, None, "root")
    rid = root.post("/api/admin/restaurants", json={"name": "Neuf", "slug": "neuf", "patron_name": "pn", "patron_password": PW}).json()["id"]
    s = root.get("/api/admin/restaurants/" + str(rid)).json()["subscription"]
    assert s["on_trial"] is True and s["status"] == "essai" and s["days_left"] in (29, 30) and s["paid_until"] == _day(30)


def test_owner_records_payments_and_extends_the_subscription(app):
    root = login(app, None, "root")
    _set(app, "UPDATE restaurants SET paid_until = ?, on_trial = 1 WHERE id = 1", _day(-10))   # expiré
    s = root.post("/api/admin/restaurants/1/subscription", json={"extend_days": 30}).json()["subscription"]
    assert s["paid_until"] == _day(30) and s["status"] == "actif" and s["on_trial"] is False   # expiré : on repart d'aujourd'hui
    s = root.post("/api/admin/restaurants/1/subscription", json={"extend_days": 30}).json()["subscription"]
    assert s["paid_until"] == _day(60)                                                          # à jour : on ajoute à la fin
    s = root.post("/api/admin/restaurants/1/subscription", json={"paid_until": _day(5)}).json()["subscription"]
    assert s["paid_until"] == _day(5) and s["status"] == "bientot"                              # date précise (peut corriger une erreur)
    for bad in ({}, {"paid_until": "demain"}, {"paid_until": _day(3000)}, {"paid_until": _day(-900)}, {"extend_days": 0}, {"extend_days": 9999}):
        assert root.post("/api/admin/restaurants/1/subscription", json=bad).status_code in (400, 422), bad
    assert root.post("/api/admin/restaurants/999/subscription", json={"extend_days": 30}).status_code == 404
    assert root.get("/api/admin/restaurants/1").json()["subscription"]["paid_until"] == _day(5)   # les refus n'ont rien changé


def test_an_expired_subscription_blocks_nothing_by_itself(app):
    _set(app, "UPDATE restaurants SET paid_until = ? WHERE id = 1", _day(-30))
    c = web(app)
    c.get("/c/tok-mama")
    assert order(c, "tok-mama") and login(app, "mama", "awa").get("/api/cashier/pending").status_code == 200   # la suspension reste un choix du propriétaire


def test_owner_can_reset_a_patrons_password_but_not_other_staff(app):
    root, old = login(app, None, "root"), login(app, "mama", "patron")
    pid = root.get("/api/admin/restaurants/1").json()["patrons"][0]["id"]
    assert root.post(f"/api/admin/users/{pid}/password", json={"password": "nouveaupass1"}).json() == {"ok": True}
    assert old.get("/api/me").status_code == 401                                                # ses sessions sont coupées
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "patron", "password": PW}).status_code == 401
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "patron", "password": "nouveaupass1"}).status_code == 200
    awa = next(u["id"] for u in login(app, "mama", "patron", "nouveaupass1").get("/api/users").json() if u["name"] == "awa")
    assert root.post(f"/api/admin/users/{awa}/password", json={"password": "pirate12345"}).status_code == 404   # pas un caissier
    admin_id = next(a["id"] for a in root.get("/api/admin/admins").json() if a["name"] == "root")
    assert root.post(f"/api/admin/users/{admin_id}/password", json={"password": "pirate12345"}).status_code == 404  # ni un administrateur
    assert root.post(f"/api/admin/users/{pid}/password", json={"password": "court"}).status_code == 422
    assert root.post("/api/admin/users/99999/password", json={"password": "nouveaupass1"}).status_code == 404


def test_owner_can_add_a_patron_when_none_is_left(app):
    root = login(app, None, "root")
    mama = login(app, "mama", "patron")
    mama_patron = next(u["id"] for u in mama.get("/api/users").json() if u["name"] == "patron")
    root.post("/api/admin/users/" + str(mama_patron) + "/password", json={"password": "nouveaupass1"})
    r = root.post("/api/admin/restaurants/1/patrons", json={"name": "relais", "role": "patron", "password": "autrepass123"})
    assert r.status_code == 200 and r.json()["role"] == "patron"                              # le rôle envoyé est ignoré : toujours patron
    assert login(app, "mama", "relais", "autrepass123").get("/api/dashboard").status_code == 200
    assert root.post("/api/admin/restaurants/1/patrons", json={"name": "relais", "role": "patron", "password": PW}).status_code == 409
    assert root.post("/api/admin/restaurants/999/patrons", json={"name": "zz", "role": "patron", "password": PW}).status_code == 404
    assert {p["name"] for p in root.get("/api/admin/restaurants/1").json()["patrons"]} == {"patron", "relais"}


def test_owner_manages_other_administrators(app):
    root = login(app, None, "root")
    assert root.post("/api/admin/admins", json={"name": "adjoint", "password": "court"}).status_code == 422       # 8 caractères minimum
    new = root.post("/api/admin/admins", json={"name": "adjoint", "password": "motdepasse-adjoint"}).json()
    assert root.post("/api/admin/admins", json={"name": "adjoint", "password": "motdepasse-adjoint"}).status_code == 409
    adj = login(app, None, "adjoint", "motdepasse-adjoint")
    assert adj.get("/api/admin/overview").status_code == 200 and adj.get("/api/kitchen").status_code == 403    # admin, jamais un restaurant
    assert {a["name"] for a in root.get("/api/admin/admins").json()} == {"root", "adjoint"}
    assert root.post(f"/api/admin/admins/{new['id']}/deactivate").status_code == 200
    assert adj.get("/api/me").status_code == 401                                                             # coupé aussitôt
    assert web(app).post("/api/login", json={"restaurant": None, "name": "adjoint", "password": "motdepasse-adjoint"}).status_code == 401
    assert root.post(f"/api/admin/admins/{new['id']}/reactivate").status_code == 200
    assert login(app, None, "adjoint", "motdepasse-adjoint").get("/api/me").status_code == 200
    my_id = next(a["id"] for a in root.get("/api/admin/admins").json() if a["name"] == "root")
    assert root.post(f"/api/admin/admins/{my_id}/deactivate").status_code == 400                             # pas soi-même
    patron_id = next(u["id"] for u in login(app, "mama", "patron").get("/api/users").json() if u["name"] == "patron")
    assert root.post(f"/api/admin/admins/{patron_id}/deactivate").status_code == 404                         # pas un patron par ce chemin


def test_owner_changes_own_password(app):
    root, other_device = login(app, None, "root"), login(app, None, "root")
    bad = root.post("/api/admin/me/password", json={"current_password": "faux-mot-de-passe", "new_password": "nouveau-mdp-123"})
    assert bad.status_code == 400 and "actuel" in bad.json()["detail"]
    assert root.post("/api/admin/me/password", json={"current_password": PW, "new_password": "court"}).status_code == 422
    assert root.post("/api/admin/me/password", json={"current_password": PW, "new_password": "nouveau-mdp-123"}).json() == {"ok": True}
    assert root.get("/api/me").status_code == 200                                                            # cette session continue
    assert other_device.get("/api/me").status_code == 401                                                    # les autres appareils sont coupés
    assert web(app).post("/api/login", json={"restaurant": None, "name": "root", "password": PW}).status_code == 401
    assert login(app, None, "root", "nouveau-mdp-123").get("/api/me").status_code == 200


# --- Sécurité ---------------------------------------------------------------------------------------

def _prod_app(tmp_path, monkeypatch):
    app = _fresh_app(tmp_path, monkeypatch, ENV="prod", BASE_URL="https://commande.exemple.com")
    from app.db import connect
    db = connect(app.state.db_path)
    salt, digest = hash_password(PW)
    db.execute("INSERT INTO users(restaurant_id, name, role, pw_salt, pw_hash) VALUES (1,'patron','patron',?,?)", (salt, digest))
    db.commit()
    return app, TestClient(app, base_url="https://commande.exemple.com")


def test_every_response_carries_the_protection_headers(app):
    c = web(app)
    for r in (c.get("/c/tok-mama"), c.get("/r/mama/caisse"), c.get("/static/client.js"), c.get("/api/client/session"), c.get("/c/inconnu")):
        h = r.headers
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY" and h["referrer-policy"] == "no-referrer"
        csp = h["content-security-policy"]
        for part in ("default-src 'self'", "script-src 'self'", "object-src 'none'", "frame-ancestors 'none'", "base-uri 'none'", "form-action 'self'"):
            assert part in csp, part
        assert "unsafe-eval" not in csp and "script-src 'self' 'unsafe" not in csp          # aucun script en ligne ni eval
        assert "camera=()" in h["permissions-policy"]
    assert c.get("/api/client/session").headers["cache-control"] == "no-store"              # les réponses privées ne sont jamais mises en cache
    assert "strict-transport-security" not in c.get("/c/tok-mama").headers                  # HSTS seulement en production (HTTPS)


def test_production_forces_https_and_hides_the_api_docs(tmp_path, monkeypatch):
    app, c = _prod_app(tmp_path, monkeypatch)
    assert "max-age=31536000" in c.get("/c/tok").headers["strict-transport-security"]
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(path).status_code == 404, path
    for bad in ("", "http://commande.exemple.com", "commande.exemple.com", "https://"):
        monkeypatch.setenv("BASE_URL", bad)
        monkeypatch.setenv("ENV", "prod")
        with pytest.raises(RuntimeError, match="BASE_URL"):
            create_app(str(tmp_path / "refus.db"))                                           # refuse de démarrer, plutôt que tourner mal protégé


def test_api_docs_are_available_in_development_only(app):
    assert web(app).get("/docs").status_code == 200 and web(app).get("/openapi.json").status_code == 200


def test_staff_cookie_is_secure_httponly_and_strict_in_production(tmp_path, monkeypatch):
    app, c = _prod_app(tmp_path, monkeypatch)
    r = c.post("/api/login", json={"restaurant": "mama", "name": "patron", "password": PW})
    cookie = r.headers["set-cookie"].lower()
    assert r.status_code == 200 and "secure" in cookie and "httponly" in cookie and "samesite=strict" in cookie
    assert c.get("/api/me").status_code == 200


def test_requests_from_another_site_cannot_change_anything(app):
    patron = login(app, "mama", "patron")
    evil = {"Origin": "https://pirate.example"}
    assert patron.post("/api/menu/items", json={"name": "X", "price": 1}, headers=evil).status_code == 403
    assert patron.post("/api/menu/items", json={"name": "X", "price": 1}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert patron.post("/api/menu/items", json={"name": "X", "price": 1}, headers={"Origin": "null"}).status_code == 403
    assert patron.delete("/api/restaurant/logo", headers=evil).status_code == 403
    assert patron.put("/api/restaurant", json={"name": "Pirate"}, headers=evil).status_code == 403
    assert patron.get("/api/restaurant").json()["name"] == "Mama"                           # rien n'a été modifié
    same = {"Origin": "http://testserver"}                                                   # nos propres pages : acceptées
    assert patron.post("/api/menu/items", json={"name": "Vrai", "price": 1}, headers=same).status_code == 200
    assert patron.post("/api/menu/items", json={"name": "Sans origine", "price": 1}).status_code == 200   # outils sans navigateur
    assert patron.get("/api/restaurant", headers=evil).status_code == 200                    # lire reste possible
    c = web(app)
    c.get("/c/tok-mama")
    assert c.post("/api/orders", json=ONE, headers=evil).status_code == 403                  # même côté client


def test_oversized_requests_are_refused_before_being_read(app):
    patron, c = login(app, "mama", "patron"), web(app)
    assert patron.post("/api/menu/items", content=b'{"name":"' + b"x" * 200_000 + b'","price":1}', headers={"Content-Type": "application/json"}).status_code == 413
    assert patron.post("/api/restaurant/logo", content=b"0" * 6_100_000).status_code == 413
    assert _upload(patron, "/api/restaurant/logo", b"0" * 5_500_000).status_code == 400    # sous le plafond des images : lu puis refusé comme image
    assert c.post("/api/payments/webhook", content=b"x" * 200_000).status_code in (401, 413)


def test_weak_passwords_are_refused_everywhere_they_can_be_set(app):
    root, patron = login(app, None, "root"), login(app, "mama", "patron")
    pid = root.get("/api/admin/restaurants/1").json()["patrons"][0]["id"]
    cases = [("court", 422), ("12345678", 400), ("password", 400), ("aaaaaaaaaa", 400), ("nouveaumdp", 200)]
    for pw, expected in cases[:-1]:
        assert patron.post("/api/users", json={"name": "emp", "role": "caissier", "password": pw}).status_code == expected, pw
        assert root.post(f"/api/admin/users/{pid}/password", json={"password": pw}).status_code == expected, pw
        assert root.post("/api/admin/admins", json={"name": "adm", "password": pw}).status_code == expected, pw
        assert root.post("/api/admin/restaurants", json={"name": "Resto", "slug": "resto-test", "patron_name": "pp", "patron_password": pw}).status_code == expected, pw
    assert patron.post("/api/users", json={"name": "emp", "role": "caissier", "password": "emp"}).status_code == 422
    assert patron.post("/api/users", json={"name": "employe-test", "role": "caissier", "password": "Employe-Test"}).status_code == 400   # = son nom
    assert root.post("/api/admin/me/password", json={"current_password": PW, "new_password": "azertyuiop"}).status_code == 400
    assert patron.post("/api/users", json={"name": "emp", "role": "caissier", "password": "Un-Bon-Mot-2-Passe"}).status_code == 200
    assert login(app, "mama", "patron").get("/api/me").status_code == 200                  # les refus n'ont rien cassé


def test_one_address_cannot_try_thousands_of_passwords(app):
    c = web(app)
    for i in range(30):                                                                      # 30 comptes différents, un essai chacun
        assert c.post("/api/login", json={"restaurant": "mama", "name": f"inconnu{i}", "password": "essai-numero-1"}).status_code == 401
    blocked = c.post("/api/login", json={"restaurant": "mama", "name": "patron", "password": PW})   # même le bon mot de passe
    assert blocked.status_code == 429 and "cette adresse" in blocked.json()["detail"]


def test_internal_errors_never_leak_details(app):
    from app.db import connect
    db = connect(app.state.db_path)
    db.execute("DROP TABLE order_items"); db.commit()
    patron = login(app, "mama", "patron")
    quiet = TestClient(app, base_url="http://testserver", raise_server_exceptions=False, cookies=patron.cookies)
    r = quiet.get("/api/dashboard")                                                     # cette requête lit order_items, qui n'existe plus
    assert r.status_code == 500 and r.json() == {"detail": "Erreur interne. Réessayez, ou contactez le support."}
    assert "sqlite" not in r.text.lower() and "order_items" not in r.text and "Traceback" not in r.text


def test_expired_sessions_are_cleaned_up_at_login(app):
    from app.db import connect
    db = connect(app.state.db_path)
    login(app, "mama", "awa")
    db.execute("UPDATE sessions SET created_at = datetime('now', '-30 hours')"); db.commit()
    assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
    login(app, "mama", "chef")
    assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1                   # l'ancienne a été supprimée


def test_pages_never_build_html_from_data():
    """Garde-fou contre l'injection de code (XSS) : les pages affichent les données avec textContent,
    jamais en les collant dans du HTML. Un plat nommé <img onerror=…> doit rester du texte."""
    import pathlib, re
    static = pathlib.Path(__file__).resolve().parent.parent / "app" / "static"
    for f in static.glob("*.js"):
        text = f.read_text(encoding="utf-8")
        for banned in ("eval(", "new Function", "document.write", "insertAdjacentHTML", "outerHTML", ".html("):
            assert banned not in text, (f.name, banned)
        for m in re.finditer(r"innerHTML\s*=\s*(.+)", text):
            assert f.name == "staff.js" and "${" not in m.group(1) and not re.search(r"\+\s*[a-zA-Z_]", m.group(1).split("'")[0]), (f.name, m.group(0)[:60])
    html_texts = "".join(p.read_text(encoding="utf-8") for p in static.glob("*.html"))
    assert not re.search(r"<[^>]+\son\w+\s*=", html_texts)                                              # aucun onclick="…" dans les pages
    assert not re.search(r"<script(?![^>]*\ssrc=)[^>]*>", html_texts)                                      # aucun script en ligne


def test_a_hostile_dish_name_is_returned_as_plain_data(app):
    patron, c = login(app, "mama", "patron"), web(app)
    evil = '<img src=x onerror=alert(1)>"\'<script>alert(2)</script>'
    patron.post("/api/menu/items", json={"name": evil, "price": 100, "description": evil})
    c.get("/c/tok-mama")
    item = next(i for g in c.get("/api/client/menu").json()["categories"] for i in g["items"] if i["name"] == evil)
    assert item["description"] == evil                                                       # stocké et renvoyé tel quel, en JSON
    assert c.get("/api/client/menu").headers["content-type"].startswith("application/json")  # jamais interprété comme une page
