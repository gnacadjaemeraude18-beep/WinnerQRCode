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
                       (f"/api/users/{mama_awa}/reset-password", {})):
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
    h = patron.get("/api/history/orders", params={"day": _day(0)}).json()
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


def test_codes_are_unique_among_waiting_orders(app, monkeypatch):
    import app.main as m
    from app.main import CODE_ALPHABET
    monkeypatch.setattr(m, "MAX_ORDERS_PER_IP", 1000)   # ce test pose 40 commandes depuis une seule adresse : le plafond par adresse n'est pas son sujet
    awa = login(app, "mama", "awa")
    # 40 commandes en attente, réparties sur 4 cartes (le plafond est de 20 par carte)
    conn = connect(app.state.db_path)
    for n in (8, 9, 10):
        conn.execute("INSERT INTO cards(restaurant_id, number, token) VALUES (1,?,?)", (n, f"tok-mama-{n}"))
    conn.commit()
    tokens = ["tok-mama", "tok-mama-8", "tok-mama-9", "tok-mama-10"]
    ids = [order(web(app), tokens[i % 4]) for i in range(40)]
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
    day = _day(0)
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
    from app.secrets_box import generate_key
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    if env.get("ENV") == "prod":
        monkeypatch.setenv("SECRETS_KEY", generate_key())    # obligatoire en production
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
    """La date du jour comme le SERVEUR la compte (heure du Bénin, UTC+1), pas celle de la machine : sinon les tests
    se trompent d'un jour entre 23 h et minuit en heure universelle."""
    from datetime import datetime, timedelta, timezone
    return ((datetime.now(timezone.utc) + timedelta(hours=1)).date() + timedelta(days=offset)).isoformat()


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


# --- Paiement en ligne : prêt à brancher, vérifié contre un FAUX service de paiement -----------------------

SECRET = "sk_test_ABCDEFGHIJKLMNOP1234"


class FakeProvider:
    """Un service de paiement simulé : l'état de chaque transaction est piloté par le test."""
    name = "fake"

    def __init__(self):
        self.tx, self.fail_create, self.fail_fetch, self.secrets_seen = {}, False, False, []

    def __call__(self, mode):          # fabrique(mode) -> fournisseur
        self.mode = mode
        return self

    def create_charge(self, secret, *, amount, description, return_url):
        from app.payments import Charge, PaymentError
        self.secrets_seen.append(secret)
        if self.fail_create:
            raise PaymentError("Le service de paiement ne répond pas")
        ref = f"tx{len(self.tx) + 1}"
        self.tx[ref] = {"state": "pending", "amount": amount, "currency": "XOF", "return_url": return_url}
        return Charge(reference=ref, pay_url=f"https://pay.example/{ref}")

    def fetch_status(self, secret, reference):
        from app.payments import PaymentError, Status
        if self.fail_fetch:
            raise PaymentError("Le service de paiement ne répond pas")
        t = self.tx[reference]
        return Status(reference=reference, state=t["state"], amount=t["amount"], currency=t["currency"])

    def check_key(self, secret):
        from app.payments import KeyRefused, PaymentError
        if secret.startswith("bad"):
            raise KeyRefused("Clé refusée par le service de paiement")
        if secret.startswith("odd"):
            raise PaymentError("Le service de paiement a refusé la demande (400)")

    def reference_from_webhook(self, payload):
        return str(payload["id"]) if payload.get("id") else None

    def approve(self, ref, **changes):
        self.tx[ref].update(state="paid", **changes)


@pytest.fixture
def fake(app):
    f = FakeProvider()
    app.state.providers["fake"] = f
    return f


def _enable_online_payment(patron, **extra):
    r = patron.put("/api/payments/settings", json={"provider": "fake", "mode": "sandbox", "secret_key": SECRET, "enabled": True, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def _pay_flow(app, fake, total_lines=None):
    """Un client commande en Mobile Money et démarre le paiement. Renvoie (client, id de commande, référence)."""
    patron, c = login(app, "mama", "patron"), web(app)
    _enable_online_payment(patron)
    oid = order(c, "tok-mama", total_lines, pay="mobile_money")
    r = c.post(f"/api/orders/{oid}/pay-mobile")
    assert r.status_code == 200, r.text
    return c, oid, r.json()["pay_url"].rsplit("/", 1)[1]


def test_payment_keys_are_encrypted_and_never_returned(app, fake):
    from app.db import connect
    patron, awa, bobo = login(app, "mama", "patron"), login(app, "mama", "awa"), login(app, "bobo", "patron")
    first = patron.get("/api/payments/settings").json()
    assert first["configured"] is False and first["providers"] == ["fake", "fedapay"] and first["webhook_url"].endswith("/api/payments/webhook/mama")
    saved = patron.put("/api/payments/settings", json={"provider": "fake", "mode": "sandbox", "secret_key": SECRET, "enabled": False}).json()
    assert saved["configured"] and saved["key_hint"] == "1234" and saved["enabled"] is False
    assert SECRET not in json.dumps(patron.get("/api/payments/settings").json()) and SECRET not in json.dumps(saved)   # jamais renvoyée
    blob = connect(app.state.db_path).execute("SELECT secret_enc FROM payment_settings WHERE restaurant_id = 1").fetchone()[0]
    assert SECRET.encode() not in bytes(blob) and SECRET[:10].encode() not in bytes(blob)                              # chiffrée en base
    assert bobo.get("/api/payments/settings").json()["configured"] is False                                            # pas celle d'un autre restaurant
    for call in (lambda: awa.get("/api/payments/settings"), lambda: awa.put("/api/payments/settings", json={"provider": "fake", "mode": "live", "secret_key": SECRET}),
                 lambda: awa.delete("/api/payments/settings"), lambda: awa.post("/api/payments/settings/test")):
        assert call().status_code == 403
    assert web(app).get("/api/payments/settings").status_code == 401
    assert login(app, None, "root").get("/api/payments/settings").status_code == 403                                   # même le propriétaire de la plateforme
    for bad in ({"provider": "inconnu", "mode": "live", "secret_key": SECRET}, {"provider": "fake", "mode": "pirate", "secret_key": SECRET},
                {"provider": "fake", "mode": "live", "secret_key": "court"}, {"provider": "fake", "mode": "live", "secret_key": "avec des espaces dedans!!"}):
        assert patron.put("/api/payments/settings", json=bad).status_code in (400, 422), bad
    assert patron.put("/api/payments/settings", json={"provider": "fake", "mode": "live"}).status_code == 400          # changer de mode exige la clé
    assert patron.put("/api/payments/settings", json={"provider": "fake", "mode": "sandbox", "enabled": False}).json()["key_hint"] == "1234"   # garder la clé
    assert patron.delete("/api/payments/settings").json()["configured"] is False


def test_a_key_that_the_service_refuses_cannot_be_enabled(app, fake):
    patron = login(app, "mama", "patron")
    r = patron.put("/api/payments/settings", json={"provider": "fake", "mode": "sandbox", "secret_key": "bad_key_0123456789", "enabled": True})
    assert r.status_code == 400 and "Activation refusée" in r.json()["detail"]
    assert patron.get("/api/payments/settings").json()["configured"] is False                       # rien n'a été enregistré
    patron.put("/api/payments/settings", json={"provider": "fake", "mode": "sandbox", "secret_key": "bad_key_0123456789", "enabled": False})
    assert patron.post("/api/payments/settings/test").status_code == 400                           # le test de connexion le dit aussi
    assert patron.put("/api/payments/settings", json={"provider": "fake", "mode": "sandbox", "enabled": True}).status_code == 400
    assert patron.put("/api/payments/settings", json={"provider": "fake", "mode": "sandbox", "secret_key": SECRET, "enabled": True}).json()["enabled"] is True
    assert patron.post("/api/payments/settings/test").json() == {"ok": True}


def test_full_online_payment_from_order_to_kitchen(app, fake):
    from app.db import connect
    chef, mama = login(app, "mama", "chef"), login(app, "mama", "patron")
    c, oid, ref = _pay_flow(app, fake, {"lines": [{"item_id": 1, "qty": 2}]})                      # 7 000 F
    sess = c.get("/api/client/session").json()
    assert sess["mobile_money"] and sess["online_payment"] and sess["simulation"] is False
    assert fake.tx[ref]["amount"] == 7000 and fake.secrets_seen == [SECRET]                        # le bon montant, la clé du restaurant
    assert fake.tx[ref]["return_url"].endswith("/c/tok-mama")                                      # le client revient sur sa page
    mine = c.get("/api/my-orders").json()[0]
    assert mine["payment_started"] and mine["pay_url"] == f"https://pay.example/{ref}" and mine["status"] == "en_attente_paiement"
    assert c.post(f"/api/orders/{oid}/pay-mobile").json()["pay_url"] == f"https://pay.example/{ref}"    # un seul paiement ouvert
    assert connect(app.state.db_path).execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
    assert chef.get("/api/kitchen").json() == []                                                   # pas payé : rien en cuisine
    fake.approve(ref)                                                                              # le client a payé chez le service
    import time; time.sleep(4.2)                                                                   # le suivi revérifie (au plus toutes les 3 à 4 s)
    assert c.get(f"/api/orders/{oid}").json()["status"] == "payee"
    assert len(chef.get("/api/kitchen").json()) == 1
    d = mama.get("/api/dashboard").json()
    assert d["by_method"] == {"mobile_money": 7000} and d["revenue"] == 7000
    row = connect(app.state.db_path).execute("SELECT status, paid_at FROM payments").fetchone()
    assert row["status"] == "paid" and row["paid_at"] is not None
    assert c.get("/api/my-orders").json()[0]["pay_url"] is None


def test_the_webhook_is_only_a_trigger_it_never_proves_anything(app, fake):
    chef = login(app, "mama", "chef")
    c, oid, ref = _pay_flow(app, fake)
    hook = lambda payload, slug="mama": web(app).post(f"/api/payments/webhook/{slug}", json=payload)
    assert hook({"id": ref, "status": "approved", "amount": 1}).json() == {"status": "created"}     # il DIT « payé » : le service dit non
    assert c.get(f"/api/orders/{oid}").json()["status"] == "en_attente_paiement" and chef.get("/api/kitchen").json() == []
    assert hook({"id": "tx999"}).status_code == 404                                                # transaction inconnue
    assert hook({"nothing": 1}).status_code == 404 and hook({"id": ref}, slug="bobo").status_code == 404   # pas chez un autre restaurant
    assert hook({"id": ref}, slug="inexistant").status_code == 404
    assert web(app).post("/api/payments/webhook/mama", content=b"pas du json").status_code == 400
    assert web(app).post("/api/payments/webhook/mama", json=[1, 2]).status_code == 400
    fake.approve(ref)
    assert hook({"entity": {"id": ref}}).json() == {"status": "paid"} or hook({"id": ref}).json() == {"status": "paid"}   # vraiment payé : réglé
    assert len(chef.get("/api/kitchen").json()) == 1
    assert hook({"id": ref}).json() == {"status": "paid"}                                          # rejeu : idempotent
    assert len(chef.get("/api/kitchen").json()) == 1
    from app.db import connect
    assert connect(app.state.db_path).execute("SELECT COUNT(*) FROM orders WHERE status != 'en_attente_paiement'").fetchone()[0] == 1


def test_the_amount_and_currency_must_match_or_the_order_is_not_released(app, fake):
    chef = login(app, "mama", "chef")
    c, oid, ref = _pay_flow(app, fake)
    fake.approve(ref, amount=1)                                                                    # payé, mais bien moins que prévu
    assert web(app).post("/api/payments/webhook/mama", json={"id": ref}).json() == {"status": "paid_orphan"}
    assert c.get(f"/api/orders/{oid}").json()["status"] == "en_attente_paiement" and chef.get("/api/kitchen").json() == []
    c2, oid2, ref2 = _pay_flow(app, fake)
    fake.approve(ref2, currency="USD")                                                             # mauvaise devise
    assert web(app).post("/api/payments/webhook/mama", json={"id": ref2}).json() == {"status": "paid_orphan"}
    assert chef.get("/api/kitchen").json() == []
    assert c.post(f"/api/orders/{oid}/cancel").status_code == 400                                  # une commande avec de l'argent non rapproché n'est jamais supprimée


def test_money_arriving_for_an_order_already_paid_another_way_is_flagged_not_lost(app, fake):
    from app.db import connect
    awa, chef = login(app, "mama", "awa"), login(app, "mama", "chef")
    c, oid, ref = _pay_flow(app, fake)
    c.post(f"/api/orders/{oid}/payment", json={"payment": "cash"})                                 # le client repasse en espèces et paie à la caisse
    assert cash(awa, oid).status_code == 200
    fake.approve(ref)                                                                              # …mais son paiement en ligne aboutit aussi
    assert web(app).post("/api/payments/webhook/mama", json={"id": ref}).json() == {"status": "paid_orphan"}
    assert len(chef.get("/api/kitchen").json()) == 1                                               # la commande n'est pas dupliquée
    assert connect(app.state.db_path).execute("SELECT status FROM payments").fetchone()[0] == "paid_orphan"   # à rembourser : trace gardée


def test_service_outages_never_release_or_lose_an_order(app, fake, caplog):
    patron, c, chef = login(app, "mama", "patron"), web(app), login(app, "mama", "chef")
    _enable_online_payment(patron)
    oid = order(c, "tok-mama", pay="mobile_money")
    fake.fail_create = True
    r = c.post(f"/api/orders/{oid}/pay-mobile")
    assert r.status_code == 502 and "espèces" in r.json()["detail"] and SECRET not in r.text
    fake.fail_create = False
    ref = c.post(f"/api/orders/{oid}/pay-mobile").json()["pay_url"].rsplit("/", 1)[1]
    fake.approve(ref); fake.fail_fetch = True                                                      # le service ne répond plus à la vérification
    import logging
    with caplog.at_level(logging.WARNING, logger="winnerqr.security"):
        assert web(app).post("/api/payments/webhook/mama", json={"id": ref}).json() == {"status": "created"}
    assert chef.get("/api/kitchen").json() == [] and SECRET not in caplog.text                     # en cas de doute : rien n'est libéré, et aucune clé dans les journaux
    fake.fail_fetch = False
    assert web(app).post("/api/payments/webhook/mama", json={"id": ref}).json() == {"status": "paid"}   # la notification suivante règle tout


def test_a_failed_payment_frees_the_order_for_cash_or_cancellation(app, fake):
    from app.db import connect
    c, oid, ref = _pay_flow(app, fake)
    assert c.post(f"/api/orders/{oid}/cancel").status_code == 400                                  # paiement en cours : pas d'annulation
    fake.tx[ref]["state"] = "failed"
    assert web(app).post("/api/payments/webhook/mama", json={"id": ref}).json() == {"status": "failed"}
    again = c.post(f"/api/orders/{oid}/pay-mobile").json()["pay_url"]                              # il peut réessayer
    assert again != f"https://pay.example/{ref}"
    fake.tx["tx2"]["state"] = "failed"
    web(app).post("/api/payments/webhook/mama", json={"id": "tx2"})
    assert c.post(f"/api/orders/{oid}/cancel").json()["cancelled"] is True
    assert connect(app.state.db_path).execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 0


def test_only_the_owner_of_a_mobile_money_order_can_start_its_payment(app, fake):
    patron, c, other, awa = login(app, "mama", "patron"), web(app), web(app), login(app, "mama", "awa")
    _enable_online_payment(patron)
    mm, cash_order = order(c, "tok-mama", pay="mobile_money"), order(c, "tok-mama", pay="cash")
    other.get("/c/tok-mama")
    assert other.post(f"/api/orders/{mm}/pay-mobile").status_code == 400                           # pas le téléphone du client
    assert c.post(f"/api/orders/{cash_order}/pay-mobile").status_code == 400                       # pas une commande en espèces
    assert web(app).post(f"/api/orders/{mm}/pay-mobile").status_code == 401
    bobo_client = web(app)
    bobo_client.get("/c/tok-bobo")
    assert bobo_client.post(f"/api/orders/{mm}/pay-mobile").status_code == 400                     # ni depuis un autre restaurant
    assert c.post(f"/api/orders/{mm}/pay-mobile").status_code == 200


def test_online_payment_is_offered_only_where_it_is_really_configured(tmp_path, monkeypatch):
    app, c = _prod_app(tmp_path, monkeypatch)
    fake_p = FakeProvider(); app.state.providers["fake"] = fake_p
    monkeypatch.setenv("MOBILE_MONEY_ENABLED", "1")
    c.get("/c/tok")
    assert c.get("/api/client/session").json()["mobile_money"] is False                           # interrupteur général fermé par défaut en production
    assert c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 1}], "payment": "mobile_money"}).status_code == 400


def test_online_payment_in_production_needs_the_master_switch_and_the_restaurant_setup(tmp_path, monkeypatch):
    from app.db import connect
    monkeypatch.setenv("MOBILE_MONEY_ENABLED", "1")
    app, c = _prod_app(tmp_path, monkeypatch)
    app.state.providers["fake"] = FakeProvider()
    c.get("/c/tok")
    assert c.get("/api/client/session").json()["mobile_money"] is False                           # interrupteur ouvert mais restaurant non configuré
    patron = TestClient(app, base_url="https://commande.exemple.com")
    assert patron.post("/api/login", json={"restaurant": "mama", "name": "patron", "password": PW}).status_code == 200
    patron.put("/api/payments/settings", json={"provider": "fake", "mode": "live", "secret_key": SECRET, "enabled": True})
    s = c.get("/api/client/session").json()
    assert s["mobile_money"] is True and s["online_payment"] is True and s["simulation"] is False
    assert c.post("/api/dev/pay/1").status_code == 404 and c.post("/api/payments/webhook", json={}).status_code in (404, 405)   # rien de « test » en production


def test_the_webhook_cannot_be_used_to_hammer_the_service(app, fake):
    c, oid, ref = _pay_flow(app, fake)
    codes = [web(app).post("/api/payments/webhook/mama", json={"id": ref}).status_code for _ in range(62)]
    assert codes[:60] == [200] * 60 and 429 in codes[60:]


def test_the_secret_box_refuses_wrong_keys():
    from app.secrets_box import SecretsBox, generate_key
    a, b = SecretsBox(generate_key()), SecretsBox(generate_key())
    token = a.encrypt("sk_live_secret")
    assert a.decrypt(token) == "sk_live_secret" and b"sk_live" not in token
    with pytest.raises(ValueError, match="illisible"):
        b.decrypt(token)
    with pytest.raises(ValueError, match="invalide"):
        SecretsBox("pas-une-cle")


def test_production_refuses_to_start_without_an_encryption_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV", "prod"); monkeypatch.setenv("BASE_URL", "https://commande.exemple.com"); monkeypatch.delenv("SECRETS_KEY", raising=False)
    with pytest.raises(RuntimeError, match="SECRETS_KEY"):
        create_app(str(tmp_path / "x.db"))
    monkeypatch.setenv("SECRETS_KEY", "invalide")
    with pytest.raises(RuntimeError, match="invalide"):
        create_app(str(tmp_path / "y.db"))


# --- L'adaptateur FedaPay : lu dans la documentation, vérifié contre une réponse simulée ------------------

def _feda(handler, mode="sandbox"):
    import httpx
    from app.payments import FedaPay
    return FedaPay(mode, client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_fedapay_adapter_follows_the_documented_flow():
    import httpx
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url), request.headers["authorization"], request.content))
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"token": "tok_1", "url": "https://process.fedapay.com/tok_1"})
        if request.method == "POST":
            return httpx.Response(200, json={"v1/transaction": {"id": 4242, "status": "pending"}})
        return httpx.Response(200, json={"v1/transaction": {"id": 4242, "status": "approved", "amount": 7000, "currency": {"iso": "XOF"}}})

    p = _feda(handler)
    ch = p.create_charge("sk_sandbox_secret", amount=7000, description="Commande n°12", return_url="https://x.example/c/tok")
    assert ch.reference == "4242" and ch.pay_url == "https://process.fedapay.com/tok_1"
    assert seen[0][:3] == ("POST", "https://sandbox-api.fedapay.com/v1/transactions", "Bearer sk_sandbox_secret")
    body = json.loads(seen[0][3])
    assert body["amount"] == 7000 and body["currency"] == {"iso": "XOF"} and body["callback_url"] == "https://x.example/c/tok"
    assert seen[1][:2] == ("POST", "https://sandbox-api.fedapay.com/v1/transactions/4242/token")
    st = p.fetch_status("sk_sandbox_secret", "4242")
    assert (st.reference, st.state, st.amount, st.currency) == ("4242", "paid", 7000, "XOF")
    assert seen[2][:2] == ("GET", "https://sandbox-api.fedapay.com/v1/transactions/4242")
    assert _feda(handler, "live").base == "https://api.fedapay.com/v1"


def test_fedapay_adapter_reads_statuses_and_errors_safely():
    import httpx
    from app.payments import PaymentError
    def with_status(status, **extra):
        return _feda(lambda r: httpx.Response(200, json={"v1/transaction": {"id": 1, "status": status, "amount": 100, "currency": {"iso": "XOF"}, **extra}}))
    assert [with_status(s).fetch_status("k", "1").state for s in ("approved", "transferred", "pending", "declined", "canceled", "bizarre")] == \
           ["paid", "paid", "pending", "failed", "failed", "pending"]                              # statut inconnu : jamais « payé »
    assert _feda(lambda r: httpx.Response(200, json={"id": 1, "status": "approved", "amount": "100.0", "currency_iso": "xof"})).fetch_status("k", "1").currency == "XOF"
    assert with_status("approved", amount="pas un nombre").fetch_status("k", "1").amount == -1     # montant illisible : ne correspondra jamais
    for status, expected in ((401, "Clé refusée"), (403, "Clé refusée"), (500, "refusé la demande"), (404, "refusé la demande")):
        with pytest.raises(PaymentError, match=expected):
            _feda(lambda r, s=status: httpx.Response(s, json={})).check_key("k")
    with pytest.raises(PaymentError, match="illisible"):
        _feda(lambda r: httpx.Response(200, content=b"<html>")).check_key("k")
    def down(request):
        raise httpx.ConnectError("réseau coupé")
    with pytest.raises(PaymentError, match="ne répond pas"):
        _feda(down).check_key("k")
    with pytest.raises(PaymentError, match="non créée"):
        _feda(lambda r: httpx.Response(200, json={"v1/transaction": {}})).create_charge("k", amount=1, description="d", return_url="https://x")
    p = _feda(lambda r: httpx.Response(200, json={}))
    assert p.reference_from_webhook({"entity": {"id": 9}}) == "9" and p.reference_from_webhook({"data": {"id": 8}}) == "8" and p.reference_from_webhook({"id": 7}) == "7"
    assert p.reference_from_webhook({"name": "x"}) is None


def test_payment_page_is_served(app):
    assert web(app).get("/r/mama/paiement").status_code == 200


# --- Mise en ligne : migrations, sauvegardes, contrôle de santé, fichiers de déploiement -----------------

def test_a_new_database_is_up_to_date_and_reopening_changes_nothing(tmp_path):
    from app.db import connect, init_db, schema_version
    path = str(tmp_path / "n.db")
    db = connect(path)
    init_db(db)
    db.execute("INSERT INTO restaurants(slug, name) VALUES ('a', 'A')"); db.commit()
    from app.db import MIGRATIONS
    last = max(v for v, _ in MIGRATIONS)
    assert schema_version(db) == last                                                                # 1 : schéma de base, puis chaque migration
    init_db(connect(path))
    assert schema_version(db) == last and db.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0] == 1


def test_future_migrations_apply_once_in_order_after_a_safety_backup(tmp_path, monkeypatch):
    import glob, sqlite3
    from app import db as dbmod
    path = str(tmp_path / "m.db")
    d = dbmod.connect(path)
    dbmod.init_db(d)
    d.execute("INSERT INTO restaurants(slug, name) VALUES ('mama', 'Mama')"); d.commit()
    real = list(dbmod.MIGRATIONS)
    n = max(v for v, _ in real)                                                                     # dernière migration réelle
    monkeypatch.setattr(dbmod, "MIGRATIONS", real + [(n + 2, "CREATE TABLE extra (x INTEGER);"), (n + 1, "ALTER TABLE restaurants ADD COLUMN phone TEXT;")])
    dbmod.init_db(dbmod.connect(path))
    d2 = dbmod.connect(path)
    assert dbmod.schema_version(d2) == n + 2
    assert [r[0] for r in d2.execute("SELECT version FROM schema_migrations ORDER BY version")] == list(range(1, n + 3))
    assert d2.execute("SELECT slug, phone FROM restaurants").fetchone()[:] == ("mama", None)      # les données sont intactes
    assert d2.execute("SELECT COUNT(*) FROM extra").fetchone()[0] == 0
    copies = glob.glob(path + f".avant-migration-{n + 1}-*")
    assert len(copies) == 1 and sqlite3.connect(copies[0]).execute("SELECT slug FROM restaurants").fetchone()[0] == "mama"
    dbmod.init_db(dbmod.connect(path))                                                              # une seconde ouverture ne rejoue rien
    assert len(glob.glob(path + ".avant-migration-*")) == 1


def test_a_failing_migration_leaves_the_database_untouched(tmp_path, monkeypatch):
    from app import db as dbmod
    path = str(tmp_path / "f.db")
    d = dbmod.connect(path)
    dbmod.init_db(d)
    d.execute("INSERT INTO restaurants(slug, name) VALUES ('mama', 'Mama')"); d.commit()
    real = list(dbmod.MIGRATIONS)
    n = max(v for v, _ in real)
    monkeypatch.setattr(dbmod, "MIGRATIONS", real + [(n + 1, "ALTER TABLE restaurants ADD COLUMN moitie TEXT;\nINSERT INTO table_qui_nexiste_pas VALUES (1);")])
    with pytest.raises(dbmod.MigrationError, match="base inchangée"):
        dbmod.init_db(dbmod.connect(path))
    d2 = dbmod.connect(path)
    assert dbmod.schema_version(d2) == n
    assert "moitie" not in [r[1] for r in d2.execute("PRAGMA table_info(restaurants)")]               # tout ou rien : pas de demi-migration
    assert d2.execute("SELECT slug FROM restaurants").fetchone()[0] == "mama"
    monkeypatch.setattr(dbmod, "MIGRATIONS", real)
    dbmod.init_db(dbmod.connect(path))                                                              # et la base reste utilisable


def test_a_database_newer_than_the_application_is_refused(tmp_path):
    from app.db import MigrationError, connect, init_db
    path = str(tmp_path / "futur.db")
    d = connect(path)
    init_db(d)
    d.execute("INSERT INTO schema_migrations(version) VALUES (99)"); d.commit()
    with pytest.raises(MigrationError, match="plus récente"):
        init_db(connect(path))
    with pytest.raises(MigrationError, match="plus récente"):
        create_app(path)                                                                            # l'application ne démarre pas dessus


def test_an_old_development_database_is_refused_with_a_clear_message(tmp_path):
    import sqlite3
    from app.db import MigrationError, connect, init_db
    path = str(tmp_path / "vieille.db")
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE restaurants (id INTEGER PRIMARY KEY, slug TEXT)"); old.commit(); old.close()
    with pytest.raises(MigrationError, match="ancienne version de développement"):
        init_db(connect(path))


def test_health_check_reports_ok_and_never_leaks_details(app):
    from app import __version__
    from app.db import connect
    r = web(app).get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok", "version": __version__, "schema": max(v for v, _ in __import__("app.db", fromlist=["MIGRATIONS"]).MIGRATIONS)}
    db = connect(app.state.db_path)
    db.execute("DROP TABLE schema_migrations"); db.commit()
    quiet = TestClient(app, base_url="http://testserver", raise_server_exceptions=False)
    bad = quiet.get("/healthz")
    assert bad.status_code == 503 and bad.json() == {"status": "erreur"} and "sqlite" not in bad.text.lower()


def test_backup_is_consistent_verified_private_and_rotated(app, tmp_path, monkeypatch):
    import os, sqlite3
    from tools import backup as bk
    _paid_order(app, 1, 1, total=4321)
    stamps = iter(f"2026010{i}-000000" for i in range(1, 6))
    monkeypatch.setattr(bk.time, "strftime", lambda fmt: next(stamps))
    dest = str(tmp_path / "sauvegardes")
    files = [bk.backup(app.state.db_path, dest, keep=3) for _ in range(5)]
    assert sorted(os.listdir(dest)) == [os.path.basename(f) for f in files[-3:]]                   # seules les 3 dernières restent, un fichier chacune
    last = files[-1]
    assert oct(os.stat(last).st_mode & 0o777) == "0o600" and oct(os.stat(dest).st_mode & 0o777) == "0o700"   # lisible par le seul propriétaire
    copy = sqlite3.connect(last)
    assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and copy.execute("SELECT total FROM orders").fetchone()[0] == 4321
    with pytest.raises(FileNotFoundError):
        bk.backup(str(tmp_path / "absente.db"), dest)


def test_backup_never_contains_the_encryption_key_or_plain_payment_keys(app, fake, tmp_path):
    from tools import backup as bk
    patron = login(app, "mama", "patron")
    _enable_online_payment(patron)
    data = open(bk.backup(app.state.db_path, str(tmp_path / "b")), "rb").read()
    assert SECRET.encode() not in data and b"SECRETS_KEY" not in data                              # la clé de paiement n'y est qu'en chiffré


def test_patron_sees_cash_taken_but_not_yet_validated_by_the_client(app):
    awa, patron, c = login(app, "mama", "awa"), login(app, "mama", "patron"), web(app)
    oid = order(c, "tok-mama", {"lines": [{"item_id": 1, "qty": 2}]})
    assert patron.get("/api/dashboard").json()["awaiting_code"] == []                               # pas encore encaissé
    code = awa.post(f"/api/cashier/{oid}/receive").json()["code"]
    w = patron.get("/api/dashboard").json()["awaiting_code"]
    assert [(x["card_number"], x["cashier"], x["total"]) for x in w] == [(7, "awa", 7000)]
    assert patron.get("/api/dashboard").json()["revenue"] == 0                                      # et ce n'est pas compté
    c.post(f"/api/orders/{oid}/confirm-cash", json={"code": code})
    assert patron.get("/api/dashboard").json()["awaiting_code"] == []
    other = login(app, "bobo", "patron").get("/api/dashboard").json()
    assert other["awaiting_code"] == []                                                             # jamais celui d'un autre restaurant


def test_deployment_files_match_the_code_and_keep_secrets_out():
    import pathlib, re
    root = pathlib.Path(__file__).resolve().parent.parent
    env_example = (root / ".env.example").read_text(encoding="utf-8")
    used = set()
    for f in list((root / "app").glob("*.py")) + list((root / "tools").glob("*.py")):
        used |= set(re.findall(r'(?:getenv|environ\.get)\(\s*"([A-Z_]+)"', f.read_text(encoding="utf-8")))
    assert used >= {"ENV", "BASE_URL", "SECRETS_KEY", "DB_PATH", "MOBILE_MONEY_ENABLED"}
    for name in sorted(used - {"PAYMENT_SECRET", "WINNERQR_AUTOSTART", "OLD_SECRETS_KEY", "NEW_SECRETS_KEY"}):   # développement, tests, et outil de rotation (variables d'un seul usage)
        assert re.search(rf"^#?\s*{name}=", env_example, re.M), f"{name} manque dans .env.example"
    assert re.search(r"^SECRETS_KEY=$", env_example, re.M) and re.search(r"^MOBILE_MONEY_ENABLED=0$", env_example, re.M)   # aucune valeur secrète livrée
    assert "https://" in env_example
    docker = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "USER app" in docker and "HEALTHCHECK" in docker and '"--workers", "1"' in docker and "ENV=prod" in docker
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    app_block = compose.split("caddy:")[0]
    assert "expose:" in app_block and "ports:" not in app_block                                     # l'application n'est pas exposée à internet
    assert re.search(r"^\.env$", (root / ".gitignore").read_text(encoding="utf-8"), re.M)
    assert ".env" in (root / ".dockerignore").read_text(encoding="utf-8")
    leaked = []
    for f in [*root.glob("app/**/*"), *root.glob("tools/*"), *root.glob("docs/*"), root / "README.md", root / "Dockerfile", root / ".env.example"]:
        if f.is_file() and f.suffix in {".py", ".js", ".md", ".html", ".css", ".example", ""}:
            if re.search(r"sk_(live|sandbox|test)_[A-Za-z0-9]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY", f.read_text(encoding="utf-8", errors="ignore")):
                leaked.append(str(f.relative_to(root)))
    assert leaked == [], f"clé secrète trouvée dans : {leaked}"


def test_encryption_key_rotation_is_all_or_nothing(app, fake, tmp_path):
    from app.db import connect
    from app.secrets_box import SecretsBox, generate_key
    from tools.rotate_secrets_key import rotate
    patron = login(app, "mama", "patron")
    _enable_online_payment(patron)
    db = connect(app.state.db_path)
    blob = lambda: bytes(db.execute("SELECT secret_enc FROM payment_settings WHERE restaurant_id = 1").fetchone()[0])
    known = generate_key()
    # on chiffre directement avec une clé connue pour tester la rotation indépendamment de l'application
    first = SecretsBox(known)
    db.execute("UPDATE payment_settings SET secret_enc = ? WHERE restaurant_id = 1", (first.encrypt(SECRET),)); db.commit()
    new_key = generate_key()
    assert rotate(app.state.db_path, known, new_key) == 1
    assert SecretsBox(new_key).decrypt(blob()) == SECRET                                           # lisible avec la nouvelle clé
    with pytest.raises(ValueError):
        SecretsBox(known).decrypt(blob())                                                          # plus avec l'ancienne
    before = blob()
    with pytest.raises(ValueError, match="illisible"):                                             # mauvaise « ancienne » clé : rien ne change
        rotate(app.state.db_path, generate_key(), generate_key())
    assert blob() == before


def test_fedapay_sandbox_and_live_keys_cannot_be_mixed_up(app):
    patron = login(app, "mama", "patron")
    put = lambda mode, key: patron.put("/api/payments/settings", json={"provider": "fedapay", "mode": mode, "secret_key": key, "enabled": False})
    sandbox, live = "sk_sandbox_" + "A1b2C3d4E5f6G7h8", "sk_live_" + "Z9y8X7w6V5u4T3s2"
    r = put("live", sandbox)
    assert r.status_code == 400 and "TEST" in r.json()["detail"] and "mode « Test »" in r.json()["detail"]
    r = put("sandbox", live)
    assert r.status_code == 400 and "RÉELLE" in r.json()["detail"]
    assert patron.get("/api/payments/settings").json()["configured"] is False                    # rien n'a été enregistré
    assert put("sandbox", sandbox).status_code == 200 and put("live", live).status_code == 200    # les bonnes combinaisons passent
    assert put("sandbox", "une-cle-sans-prefixe-connu-0123456789").status_code == 200             # une clé au format inconnu n'est pas bloquée


def test_the_fedapay_key_prefix_rule_is_read_correctly():
    from app.payments import FedaPay
    assert FedaPay.key_mode("sk_sandbox_abc") == "sandbox" and FedaPay.key_mode("sk_live_abc") == "live"
    assert FedaPay.key_mode("pk_live_abc") is None and FedaPay.key_mode("") is None


def test_an_unexpected_answer_from_the_service_warns_but_a_refused_key_still_blocks(app, fake):
    patron = login(app, "mama", "patron")
    odd = patron.put("/api/payments/settings", json={"provider": "fake", "mode": "sandbox", "secret_key": "odd_key_0123456789ab", "enabled": True})
    assert odd.status_code == 200 and odd.json()["enabled"] is True                                 # pas bloqué : le vrai test est un paiement
    assert "n'a pas pu confirmer" in odd.json()["warning"] and "(400)" in odd.json()["warning"] and "paiement de test" in odd.json()["warning"]
    assert "warning" not in patron.get("/api/payments/settings").json()
    refused = patron.put("/api/payments/settings", json={"provider": "fake", "mode": "sandbox", "secret_key": "bad_key_0123456789ab", "enabled": True})
    assert refused.status_code == 400 and "Activation refusée" in refused.json()["detail"]          # une clé refusée bloque toujours


def test_a_payment_is_settled_even_when_the_service_does_not_state_the_currency(app, fake):
    chef = login(app, "mama", "chef")
    c, oid, ref = _pay_flow(app, fake)
    fake.approve(ref, currency="")                                                                 # la réponse ne précise pas la devise
    assert web(app).post("/api/payments/webhook/mama", json={"id": ref}).json() == {"status": "paid"}
    assert len(chef.get("/api/kitchen").json()) == 1
    c2, oid2, ref2 = _pay_flow(app, fake)
    fake.approve(ref2, currency="EUR")                                                             # une devise DIFFÉRENTE reste refusée
    assert web(app).post("/api/payments/webhook/mama", json={"id": ref2}).json() == {"status": "paid_orphan"}
    c3, oid3, ref3 = _pay_flow(app, fake)
    fake.approve(ref3, currency="", amount=1)                                                      # et le montant doit toujours correspondre
    assert web(app).post("/api/payments/webhook/mama", json={"id": ref3}).json() == {"status": "paid_orphan"}


def test_the_status_the_service_really_sent_is_written_to_the_logs_when_a_payment_stays_pending(app, fake, caplog):
    import logging
    c, oid, ref = _pay_flow(app, fake)
    with caplog.at_level(logging.INFO, logger="winnerqr.security"):
        web(app).post("/api/payments/webhook/mama", json={"id": ref})
    assert "pas encore payé" in caplog.text                                                        # le diagnostic existe pour comprendre un blocage


def test_fedapay_key_check_tries_both_list_addresses_and_only_a_401_403_is_final():
    import httpx
    from app.payments import KeyRefused, PaymentError
    calls = []
    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(400 if request.url.path.endswith("/transactions") else 200, json={})
    _feda(handler).check_key("k")                                                                   # la 1re adresse dit 400, la 2e accepte : clé valide
    assert calls == ["/v1/transactions", "/v1/transactions/search"]
    with pytest.raises(PaymentError, match=r"\(400\)") as e:
        _feda(lambda r: httpx.Response(400, json={})).check_key("k")                                # rien de concluant : message clair, sans « clé refusée »
    assert not isinstance(e.value, KeyRefused)
    seen = []
    def refuse(request):
        seen.append(request.url.path)
        return httpx.Response(401, json={})
    with pytest.raises(KeyRefused):
        _feda(refuse).check_key("k")
    assert seen == ["/v1/transactions"]                                                             # un refus est définitif : on ne cherche pas plus loin
    st = _feda(lambda r: httpx.Response(200, json={"v1/transaction": {"id": 1, "status": "approved", "amount": 100}})).fetch_status("k", "1")
    assert st.currency == "" and st.state == "paid" and st.detail == "approved"                      # devise absente : lue comme « non précisée »


# --- Mots de passe : personne ne connaît celui d'un autre ----------------------------------------------

import re as _re

TEMP_FORMAT = r"^{who}-{role}-[A-HJ-KM-NP-Z2-9]{{4}}-[A-HJ-KM-NP-Z2-9]{{4}}$"   # nom - poste - 8 caractères au hasard
NEW_PW = "Mon-Nouveau-Mdp-1"


def _create(patron, name, role):
    r = patron.post("/api/users", json={"name": name, "role": role})
    assert r.status_code == 200, r.text
    return r.json()


def _first_login(app, restaurant, name, temp, new_pw=NEW_PW):
    c = web(app)
    r = c.post("/api/login", json={"restaurant": restaurant, "name": name, "password": temp})
    assert r.status_code == 200 and r.json()["must_change_password"] is True, r.text
    assert c.post("/api/me/password", json={"current_password": temp, "new_password": new_pw}).status_code == 200
    return c


def _state(patron, name):
    return next(u for u in patron.get("/api/users").json() if u["name"] == name)


def test_the_system_generates_the_temporary_password_from_name_role_and_8_random_characters(app):
    from app.db import connect
    patron = login(app, "mama", "patron")
    a = _create(patron, "Éléonore", "caissier")
    assert _re.match(TEMP_FORMAT.format(who="Eleonore", role="Caissier"), a["temporary_password"]), a["temporary_password"]
    assert a["expires_in_days"] == 7 and "password" not in a
    assert _re.match(TEMP_FORMAT.format(who="Koffi", role="Cuisine"), _create(patron, "koffi", "cuisine")["temporary_password"])
    assert _re.match(TEMP_FORMAT.format(who="Compte", role="Patron"), _create(patron, "日本人", "patron")["temporary_password"])   # nom sans lettres latines
    again = {_create(patron, f"emp{i}", "caissier")["temporary_password"] for i in range(30)}
    assert len(again) == 30                                                                       # la partie aléatoire change à chaque fois
    db = connect(app.state.db_path)
    hashes = " ".join(r[0] + r[1] for r in db.execute("SELECT pw_salt, pw_hash FROM users"))
    assert a["temporary_password"] not in hashes and "Eleonore-Caissier" not in hashes             # jamais gardé en clair
    listing = json.dumps(patron.get("/api/users").json())
    assert "temporary" not in listing and a["temporary_password"] not in listing                   # impossible à relire ensuite
    # le créateur ne CHOISIT rien : un mot de passe envoyé est ignoré
    r = patron.post("/api/users", json={"name": "choisi", "role": "cuisine", "password": "Choisi-Par-Le-Patron-1"}).json()
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "choisi", "password": "Choisi-Par-Le-Patron-1"}).status_code == 401
    assert patron.post("/api/users", json={"name": "x1", "role": "pirate"}).status_code == 400
    dup = patron.post("/api/users", json={"name": "awa", "role": "caissier"})
    assert dup.status_code == 409 and "temporary" not in dup.text


def test_first_login_forces_a_new_password_and_everything_else_stays_closed_until_then(app):
    patron = login(app, "mama", "patron")
    temp = _create(patron, "nadia", "caissier")["temporary_password"]
    second_device = web(app)
    second_device.post("/api/login", json={"restaurant": "mama", "name": "nadia", "password": temp})
    c = web(app)
    r = c.post("/api/login", json={"restaurant": "mama", "name": "nadia", "password": temp})
    assert r.json() == {"name": "nadia", "role": "caissier", "must_change_password": True}
    for path in ("/api/cashier/pending", "/api/dashboard", "/api/menu/items", "/api/restaurant", "/api/history?start=2026-01-01&end=2026-01-02"):
        g = c.get(path)
        assert g.status_code == 403 and g.json()["detail"] == "password_change_required", path          # tout est fermé
    assert c.post("/api/cashier/1/receive").status_code == 403 and c.post("/api/orders/1/cancel").status_code in (400, 404)
    assert c.get("/api/me").json()["must_change_password"] is True                                       # sauf savoir où on en est…
    change = lambda cur, new: c.post("/api/me/password", json={"current_password": cur, "new_password": new})
    assert change("pas-le-bon", NEW_PW).status_code == 400                                               # …et changer son mot de passe
    assert change(temp, temp).status_code == 400 and "différent" in change(temp, temp).json()["detail"]
    assert change(temp, "12345678").status_code == 400 and change(temp, "Nadia").status_code == 422     # courant, ou trop court


def test_after_the_first_change_the_account_is_normal_and_the_temporary_password_is_dead(app):
    patron = login(app, "mama", "patron")
    temp = _create(patron, "nadia", "caissier")["temporary_password"]
    assert _state(patron, "nadia")["state"] == "jamais_connecte" and _state(patron, "nadia")["last_login_at"] is None
    other = web(app)
    other.post("/api/login", json={"restaurant": "mama", "name": "nadia", "password": temp})          # un 2e appareil, avec le provisoire
    assert _state(patron, "nadia")["state"] == "a_changer"                                              # connectée, mais pas encore son vrai mot de passe
    c = web(app)
    c.post("/api/login", json={"restaurant": "mama", "name": "nadia", "password": temp})
    assert c.post("/api/me/password", json={"current_password": temp, "new_password": NEW_PW}).status_code == 200
    assert c.get("/api/me").json()["must_change_password"] is False
    assert c.get("/api/cashier/pending").status_code == 200                                             # accès normal
    assert other.get("/api/me").status_code == 401                                                      # les autres appareils sont coupés
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "nadia", "password": temp}).status_code == 401
    ok = web(app).post("/api/login", json={"restaurant": "mama", "name": "nadia", "password": NEW_PW})
    assert ok.status_code == 200 and ok.json()["must_change_password"] is False
    st = _state(patron, "nadia")
    assert st["state"] == "actif" and st["last_login_at"] is not None


def test_nobody_else_can_use_a_temporary_password_after_the_person_has_changed_it(app):
    patron = login(app, "mama", "patron")
    created = _create(patron, "nadia", "caissier")
    _first_login(app, "mama", "nadia", created["temporary_password"])
    # le patron, qui connaissait le provisoire, ne peut plus entrer
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "nadia", "password": created["temporary_password"]}).status_code == 401
    assert patron.get("/api/me").status_code == 200                                                    # le patron, lui, n'a rien perdu


def test_a_temporary_password_expires_and_is_shortened_once_used(app):
    from app.db import connect
    db = connect(app.state.db_path)
    patron = login(app, "mama", "patron")
    temp = _create(patron, "nadia", "caissier")["temporary_password"]
    db.execute("UPDATE users SET temp_expires_at = datetime('now', '-1 minutes') WHERE name = 'nadia'"); db.commit()
    assert _state(patron, "nadia")["state"] == "provisoire_expire"
    r = web(app).post("/api/login", json={"restaurant": "mama", "name": "nadia", "password": temp})
    assert r.status_code == 401 and "expiré" in r.json()["detail"]
    # un nouveau provisoire repart à zéro
    uid = _state(patron, "nadia")["id"]
    new_temp = patron.post(f"/api/users/{uid}/reset-password").json()["temporary_password"]
    assert db.execute("SELECT temp_expires_at > datetime('now', '+6 days') FROM users WHERE id = ?", (uid,)).fetchone()[0] == 1
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "nadia", "password": new_temp}).status_code == 200
    soon = db.execute("SELECT temp_expires_at <= datetime('now', '+61 minutes') FROM users WHERE id = ?", (uid,)).fetchone()[0]
    assert soon == 1                                                                                   # utilisé : il ne reste qu'une heure pour choisir le vrai


def test_everyone_changes_their_own_password_at_any_time(app):
    for restaurant, name in (("mama", "awa"), ("mama", "chef"), ("mama", "patron"), (None, "root")):
        c = login(app, restaurant, name)
        other_device = login(app, restaurant, name)
        assert c.post("/api/me/password", json={"current_password": "faux", "new_password": NEW_PW}).status_code == 400
        assert c.post("/api/me/password", json={"current_password": PW, "new_password": PW}).status_code == 400   # identique
        assert c.post("/api/me/password", json={"current_password": PW, "new_password": "azertyuiop"}).status_code == 400
        assert c.post("/api/me/password", json={"current_password": PW, "new_password": "court"}).status_code == 422
        assert c.post("/api/me/password", json={"current_password": PW, "new_password": NEW_PW}).status_code == 200
        assert c.get("/api/me").status_code == 200 and other_device.get("/api/me").status_code == 401     # ici oui, ailleurs non
        assert web(app).post("/api/login", json={"restaurant": restaurant, "name": name, "password": PW}).status_code == 401
        assert web(app).post("/api/login", json={"restaurant": restaurant, "name": name, "password": NEW_PW}).status_code == 200
    assert web(app).post("/api/me/password", json={"current_password": PW, "new_password": NEW_PW}).status_code == 401   # il faut être connecté


def test_guessing_the_current_password_through_the_change_form_is_blocked(app):
    c = login(app, "mama", "awa")
    for _ in range(5):
        assert c.post("/api/me/password", json={"current_password": "faux-mot-de-passe", "new_password": NEW_PW}).status_code == 400
    r = c.post("/api/me/password", json={"current_password": PW, "new_password": NEW_PW})
    assert r.status_code == 429                                                                          # même le bon, pendant quelques minutes


def test_a_patron_reset_gives_a_new_temporary_password_and_forces_a_new_change(app):
    patron = login(app, "mama", "patron")
    awa = login(app, "mama", "awa")
    uid = _state(patron, "awa")["id"]
    r = patron.post(f"/api/users/{uid}/reset-password").json()
    assert _re.match(TEMP_FORMAT.format(who="Awa", role="Caissier"), r["temporary_password"]) and r["expires_in_days"] == 7
    assert awa.get("/api/me").status_code == 401                                                        # sa session est coupée
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "awa", "password": PW}).status_code == 401   # l'ancien aussi
    c = web(app)
    assert c.post("/api/login", json={"restaurant": "mama", "name": "awa", "password": r["temporary_password"]}).json()["must_change_password"] is True
    assert c.get("/api/cashier/pending").status_code == 403
    assert patron.post(f"/api/users/{_state(patron, 'patron')['id']}/reset-password").status_code == 400   # pas pour soi-même
    assert login(app, "bobo", "patron").post(f"/api/users/{uid}/reset-password").status_code == 404        # pas un autre restaurant
    assert login(app, "mama", "chef").post(f"/api/users/{uid}/reset-password").status_code == 403          # ni un employé
    assert web(app).post(f"/api/users/{uid}/reset-password").status_code == 401
    assert patron.post("/api/users/99999/reset-password").status_code == 404


def test_the_owner_never_chooses_a_patrons_password(app):
    root = login(app, None, "root")
    made = root.post("/api/admin/restaurants", json={"name": "Chez Ayaba", "slug": "chez-ayaba", "patron_name": "ayaba",
                                                    "patron_password": "Choisi-Par-Le-Proprietaire-1", "cards": 3}).json()
    assert _re.match(TEMP_FORMAT.format(who="Ayaba", role="Patron"), made["temporary_password"]) and made["expires_in_days"] == 7
    assert web(app).post("/api/login", json={"restaurant": "chez-ayaba", "name": "ayaba", "password": "Choisi-Par-Le-Proprietaire-1"}).status_code == 401
    c = web(app)
    assert c.post("/api/login", json={"restaurant": "chez-ayaba", "name": "ayaba", "password": made["temporary_password"]}).json()["must_change_password"] is True
    assert c.get("/api/dashboard").status_code == 403 and c.get("/api/cards").status_code == 403         # rien avant d'avoir choisi le sien
    assert c.post("/api/me/password", json={"current_password": made["temporary_password"], "new_password": NEW_PW}).status_code == 200
    assert c.get("/api/cards").json() == [1, 2, 3]
    detail = root.get("/api/admin/restaurants/" + str(made["id"])).json()
    assert detail["patrons"][0]["state"] == "actif" and made["temporary_password"] not in json.dumps(detail)
    pid = detail["patrons"][0]["id"]
    # mot de passe oublié : un nouveau provisoire, le propriétaire ne connaît jamais le vrai
    again = root.post(f"/api/admin/users/{pid}/reset-password").json()
    assert _re.match(TEMP_FORMAT.format(who="Ayaba", role="Patron"), again["temporary_password"])
    assert c.get("/api/me").status_code == 401                                                           # session du patron coupée
    assert root.get("/api/admin/restaurants/" + str(made["id"])).json()["patrons"][0]["state"] == "jamais_connecte"
    awa_id = next(u["id"] for u in login(app, "mama", "patron").get("/api/users").json() if u["name"] == "awa")
    assert root.post(f"/api/admin/users/{awa_id}/reset-password").status_code == 404                     # pas un employé
    root_id = next(a["id"] for a in root.get("/api/admin/admins").json() if a["name"] == "root")
    assert root.post(f"/api/admin/users/{root_id}/reset-password").status_code == 404                    # ni un administrateur
    # un patron ajouté : provisoire généré, nom seulement
    p2 = root.post(f"/api/admin/restaurants/{made['id']}/patrons", json={"name": "relais", "role": "patron", "password": "ignoré-ignoré-1"}).json()
    assert _re.match(TEMP_FORMAT.format(who="Relais", role="Patron"), p2["temporary_password"])
    assert root.post(f"/api/admin/restaurants/{made['id']}/patrons", json={"name": "relais"}).status_code == 409


def test_a_new_administrator_must_choose_their_own_password_before_doing_anything(app):
    root = login(app, None, "root")
    made = root.post("/api/admin/admins", json={"name": "adjoint", "password": "Choisi-Par-Moi-12"}).json()
    assert _re.match(TEMP_FORMAT.format(who="Adjoint", role="Admin"), made["temporary_password"])
    assert web(app).post("/api/login", json={"restaurant": None, "name": "adjoint", "password": "Choisi-Par-Moi-12"}).status_code == 401
    c = web(app)
    assert c.post("/api/login", json={"restaurant": None, "name": "adjoint", "password": made["temporary_password"]}).json()["must_change_password"] is True
    assert c.get("/api/admin/overview").status_code == 403 and c.get("/api/admin/admins").status_code == 403
    assert c.post("/api/me/password", json={"current_password": made["temporary_password"], "new_password": NEW_PW}).status_code == 200
    assert c.get("/api/admin/overview").status_code == 200
    assert next(a for a in root.get("/api/admin/admins").json() if a["name"] == "adjoint")["state"] == "actif"
    assert root.post("/api/admin/admins", json={"name": "adjoint"}).status_code == 409


def test_every_owner_route_is_closed_to_restaurants_and_to_anonymous_visitors(app):
    patron, awa = login(app, "mama", "patron"), login(app, "mama", "awa")
    routes = [("get", "/api/admin/overview"), ("get", "/api/admin/restaurants/1"), ("get", "/api/admin/admins"),
              ("post", "/api/admin/restaurants/1/subscription"), ("post", "/api/admin/users/1/reset-password"),
              ("post", "/api/admin/restaurants/1/patrons"), ("post", "/api/admin/admins"),
              ("post", "/api/admin/admins/1/deactivate"), ("delete", "/api/admin/users/1"), ("delete", "/api/admin/admins/1"),
              ("post", "/api/admin/restaurants/1/delete")]
    for method, path in routes:
        assert getattr(web(app), method)(path).status_code == 401, path
        assert getattr(patron, method)(path).status_code == 403, path
        assert getattr(awa, method)(path).status_code == 403, path
    assert login(app, None, "root").get("/api/admin/overview").status_code == 200


def test_the_first_administrator_created_from_the_command_line_is_not_forced_to_change(tmp_path):
    import subprocess, sys
    db = str(tmp_path / "cli.db")
    root = __import__("pathlib").Path(__file__).resolve().parent.parent
    run = subprocess.run([sys.executable, "-m", "tools.create_admin", "moi", "Un-Bon-Mot-2-Passe"], cwd=root,
                         env={**__import__("os").environ, "DB_PATH": db}, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    app2 = create_app(db)
    c = TestClient(app2, base_url="http://testserver")
    assert c.post("/api/login", json={"restaurant": None, "name": "moi", "password": "Un-Bon-Mot-2-Passe"}).json()["must_change_password"] is False
    assert c.get("/api/admin/overview").status_code == 200                                               # c'est la personne elle-même : pas de provisoire


# --- Suppressions --------------------------------------------------------------------------------------

def _cash_order(app, token="tok-mama", cashier=None):
    oid = order(web(app), token, {"lines": [{"item_id": 1, "qty": 2}]})
    assert cash(cashier, oid).status_code == 200
    return oid


def test_a_patron_deletes_an_account_that_never_handled_money(app):
    from app.db import connect
    patron = login(app, "mama", "patron")
    created = _create(patron, "stagiaire", "caissier")
    first = _first_login(app, "mama", "stagiaire", created["temporary_password"])
    uid = _state(patron, "stagiaire")["id"]
    assert patron.delete(f"/api/users/{uid}").json() == {"ok": True, "history_kept": False}
    assert first.get("/api/me").status_code == 401                                                       # déconnecté aussitôt
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "stagiaire", "password": NEW_PW}).status_code == 401
    assert "stagiaire" not in [u["name"] for u in patron.get("/api/users").json()]
    assert connect(app.state.db_path).execute("SELECT COUNT(*) FROM users WHERE name = 'stagiaire'").fetchone()[0] == 0   # plus aucune trace
    assert _create(patron, "stagiaire", "cuisine")["temporary_password"]                                # le nom est réutilisable


def test_deleting_an_account_that_took_cash_keeps_the_name_in_the_history_only(app):
    patron, awa = login(app, "mama", "patron"), login(app, "mama", "awa")
    oid = _cash_order(app, cashier=awa)
    uid = _state(patron, "awa")["id"]
    assert patron.delete(f"/api/users/{uid}").json() == {"ok": True, "history_kept": True}
    assert awa.get("/api/me").status_code == 401 and web(app).post("/api/login", json={"restaurant": "mama", "name": "awa", "password": PW}).status_code == 401
    assert "awa" not in [u["name"] for u in patron.get("/api/users").json()] and not any("supprimé" in u["name"] for u in patron.get("/api/users").json())
    d = patron.get("/api/dashboard").json()
    assert d["cash_by_cashier"] == [{"name": "awa (supprimé)", "orders": 1, "total": 7000}]              # on sait toujours qui a pris l'argent
    day = _day(0)
    assert patron.get("/api/history/orders", params={"day": day}).json()[0]["cashier"] == "awa (supprimé)"
    new = _create(patron, "awa", "caissier")                                                             # une nouvelle « awa » : jamais confondue avec l'ancienne
    new_awa = _first_login(app, "mama", "awa", new["temporary_password"])
    assert cash(new_awa, order(web(app), "tok-mama")).status_code == 200
    assert {x["name"] for x in patron.get("/api/dashboard").json()["cash_by_cashier"]} == {"awa (supprimé)", "awa"}
    assert patron.delete(f"/api/users/{_state(patron, 'awa')['id']}").json()["history_kept"] is True
    assert {x["name"] for x in patron.get("/api/dashboard").json()["cash_by_cashier"]} == {"awa (supprimé)", f"awa (supprimé {_state_deleted_id(app, 'awa')})"}


def _state_deleted_id(app, base):
    from app.db import connect
    return connect(app.state.db_path).execute("SELECT id FROM users WHERE name LIKE ? AND name != ? ORDER BY id DESC", (f"{base} (supprimé %", f"{base} (supprimé)")).fetchone()[0]


def test_a_deleted_cashiers_waiting_customer_is_not_lost(app):
    patron, awa, koffi = login(app, "bobo", "patron"), login(app, "bobo", "awa"), login(app, "bobo", "koffi")
    c = web(app)
    oid = order(c, "tok-bobo", {"lines": [{"item_id": 5, "qty": 1}]})
    code = awa.post(f"/api/cashier/{oid}/receive").json()["code"]                                       # argent pris, code pas encore tapé
    patron.delete(f"/api/users/{_state(patron, 'awa')['id']}")
    row = koffi.get("/api/cashier/pending").json()[0]
    assert row["received_by"] == "awa (supprimé)" and row["code"] == code                                # la commande reste utilisable
    assert c.post(f"/api/orders/{oid}/confirm-cash", json={"code": code}).status_code == 200            # le client peut valider


def test_account_deletion_rules(app):
    patron, awa, bobo = login(app, "mama", "patron"), login(app, "mama", "awa"), login(app, "bobo", "patron")
    me_id, awa_id = _state(patron, "patron")["id"], _state(patron, "awa")["id"]
    assert patron.delete(f"/api/users/{me_id}").status_code == 400                                       # pas soi-même
    assert awa.delete(f"/api/users/{awa_id}").status_code == 403 and web(app).delete(f"/api/users/{awa_id}").status_code == 401
    assert bobo.delete(f"/api/users/{awa_id}").status_code == 404                                        # pas un autre restaurant
    assert patron.delete("/api/users/99999").status_code == 404
    assert awa.get("/api/me").status_code == 200                                                         # rien n'a été supprimé
    second = _create(patron, "adjoint", "patron")                                                        # un collègue patron peut être supprimé
    assert patron.delete(f"/api/users/{_state(patron, 'adjoint')['id']}").json()["ok"] is True
    assert patron.delete(f"/api/users/{awa_id}").status_code == 200 and patron.delete(f"/api/users/{awa_id}").status_code == 404   # une seule fois


def test_the_owner_deletes_patrons_and_other_administrators(app):
    root = login(app, None, "root")
    pid = next(p["id"] for p in root.get("/api/admin/restaurants/1").json()["patrons"])
    patron = login(app, "mama", "patron")
    assert root.delete(f"/api/admin/users/{pid}").json() == {"ok": True, "history_kept": False}
    assert patron.get("/api/me").status_code == 401
    assert root.get("/api/admin/restaurants/1").json()["patrons"] == []                                  # le restaurant peut recevoir un nouveau patron
    adj = root.post("/api/admin/admins", json={"name": "adjoint"}).json()
    my_id = next(a["id"] for a in root.get("/api/admin/admins").json() if a["name"] == "root")
    assert root.delete(f"/api/admin/admins/{my_id}").status_code == 400                                  # pas soi-même
    assert root.delete(f"/api/admin/users/{adj['id']}").status_code == 404                               # un administrateur n'est pas un patron
    assert root.delete(f"/api/admin/admins/{pid}").status_code == 404                                    # ni l'inverse
    assert root.delete(f"/api/admin/admins/{adj['id']}").json()["ok"] is True
    assert {a["name"] for a in root.get("/api/admin/admins").json()} == {"root"}
    assert web(app).post("/api/login", json={"restaurant": None, "name": "adjoint", "password": adj["temporary_password"]}).status_code == 401


def test_deleting_a_restaurant_is_guarded_backed_up_and_complete(app, fake):
    import glob, sqlite3
    from app.db import connect
    root, awa, patron = login(app, None, "root"), login(app, "mama", "awa"), login(app, "mama", "patron")
    _cash_order(app, cashier=awa)
    bobo_awa = login(app, "bobo", "awa")
    bobo_order = order(web(app), "tok-bobo", {"lines": [{"item_id": 5, "qty": 1}]})
    assert cash(bobo_awa, bobo_order).status_code == 200
    _enable_online_payment(patron)
    mama = 1
    deny = lambda body, status, text: (lambda r: (r.status_code == status and text in r.json()["detail"]))(root.post(f"/api/admin/restaurants/{mama}/delete", json=body))
    assert deny({"confirm": "mama"}, 400, "Suspendez d'abord")                                            # d'abord suspendre
    root.post(f"/api/admin/restaurants/{mama}/suspend")
    assert deny({"confirm": "MAMA"}, 400, "tapez exactement") and deny({"confirm": ""}, 400, "tapez exactement")   # adresse retapée à la main
    assert root.post("/api/admin/restaurants/999/delete", json={"confirm": "x"}).status_code == 404
    for who in (patron, awa, web(app)):
        assert who.post(f"/api/admin/restaurants/{mama}/delete", json={"confirm": "mama"}).status_code in (401, 403)
    db = connect(app.state.db_path)
    db.execute("INSERT INTO payments(restaurant_id, order_id, provider, reference, amount, status) VALUES (1, 1, 'fake', 'orphan1', 7000, 'paid_orphan')"); db.commit()
    assert deny({"confirm": "mama"}, 400, "paiements en ligne")                                           # de l'argent à rembourser : refusé
    db.execute("UPDATE payments SET status = 'paid'"); db.commit()
    result = root.post(f"/api/admin/restaurants/{mama}/delete", json={"confirm": "mama"}).json()
    assert result["ok"] is True and result["backup"].startswith("t.db.avant-suppression-mama-")
    copy = glob.glob(app.state.db_path + ".avant-suppression-mama-*")
    assert len(copy) == 1 and sqlite3.connect(copy[0]).execute("SELECT slug FROM restaurants WHERE id = 1").fetchone()[0] == "mama"   # de quoi revenir en arrière
    assert sqlite3.connect(copy[0]).execute("SELECT COUNT(*) FROM orders WHERE restaurant_id = 1").fetchone()[0] >= 1
    # plus rien de ce restaurant, nulle part
    for table in ("users", "cards", "menu_items", "categories", "orders", "payments", "payment_settings"):
        assert db.execute(f"SELECT COUNT(*) FROM {table} WHERE restaurant_id = 1").fetchone()[0] == 0, table
    assert db.execute("SELECT COUNT(*) FROM restaurants WHERE id = 1").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM order_items WHERE order_id NOT IN (SELECT id FROM orders)").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM sessions WHERE user_id NOT IN (SELECT id FROM users)").fetchone()[0] == 0
    assert patron.get("/api/me").status_code == 401 and awa.get("/api/me").status_code == 401
    assert web(app).get("/c/tok-mama").status_code == 404                                                # ses QR codes ne mènent plus nulle part
    assert web(app).post("/api/login", json={"restaurant": "mama", "name": "patron", "password": PW}).status_code == 401
    # l'autre restaurant n'a pas bougé
    bp = login(app, "bobo", "patron")
    assert bp.get("/api/dashboard").json()["orders"] == 1 and len(bp.get("/api/users").json()) == 4 and bp.get("/api/cards").json() == [7]
    assert {r["slug"] for r in root.get("/api/admin/overview").json()["restaurants_list"]} == {"bobo"}
    assert root.post(f"/api/admin/restaurants/{mama}/delete", json={"confirm": "mama"}).status_code == 404   # une seule fois


def test_a_card_link_can_be_shared_and_opens_the_client_page(app):
    patron, awa = login(app, "mama", "patron"), login(app, "mama", "awa")
    url = patron.get("/api/cards/7/link").json()["url"]
    assert url == "http://testserver/c/tok-mama"                                                   # c'est le lien contenu dans le QR code
    friend = web(app)                                                                              # quelqu'un d'ailleurs, sans compte : il ouvre le lien
    assert friend.get(url.replace("http://testserver", "")).status_code == 200
    assert order(friend, "tok-mama")
    assert patron.get("/api/cards/99/link").status_code == 404
    assert login(app, "bobo", "patron").get("/api/cards/7/link").json()["url"].endswith("/c/tok-bobo")   # chacun ses cartes
    assert awa.get("/api/cards/7/link").status_code == 403 and web(app).get("/api/cards/7/link").status_code == 401


def test_a_payment_key_that_can_no_longer_be_read_is_reported_and_not_offered_to_clients(app, fake):
    """Cas réel : SECRETS_KEY a changé après l'enregistrement de la clé. Plus d'erreur 502 mystérieuse chez le client."""
    from app.db import connect
    from app.secrets_box import SecretsBox, generate_key
    patron, c = login(app, "mama", "patron"), web(app)
    _enable_online_payment(patron)
    c.get("/c/tok-mama")
    assert c.get("/api/client/session").json()["online_payment"] is True and patron.get("/api/payments/settings").json()["key_unreadable"] is False
    oid = order(web(app), "tok-mama", pay="mobile_money")
    db = connect(app.state.db_path)
    db.execute("UPDATE payment_settings SET secret_enc = ?", (SecretsBox(generate_key()).encrypt(SECRET),)); db.commit()   # chiffrée avec une AUTRE clé
    view = patron.get("/api/payments/settings").json()
    assert view["key_unreadable"] is True and view["enabled"] is True and SECRET not in json.dumps(view)               # le patron le voit
    sess = c.get("/api/client/session").json()
    assert sess["online_payment"] is False and sess["simulation"] is True                                              # développement : retour au paiement simulé
    client = web(app)
    client.get("/c/tok-mama")
    r = client.post(f"/api/orders/{oid}/pay-mobile")
    assert r.status_code in (200, 400) and r.status_code != 502                                                       # plus de 502 : un message clair, ou la simulation
    fixed = patron.put("/api/payments/settings", json={"provider": "fake", "mode": "sandbox", "secret_key": SECRET, "enabled": True}).json()
    assert fixed["key_unreadable"] is False                                                                           # ressaisir la clé répare tout
    assert c.get("/api/client/session").json()["online_payment"] is True


def test_in_production_an_unreadable_key_removes_mobile_money_for_clients(tmp_path, monkeypatch):
    from app.db import connect
    from app.secrets_box import SecretsBox, generate_key
    monkeypatch.setenv("MOBILE_MONEY_ENABLED", "1")
    app, c = _prod_app(tmp_path, monkeypatch)
    app.state.providers["fake"] = FakeProvider()
    patron = TestClient(app, base_url="https://commande.exemple.com")
    patron.post("/api/login", json={"restaurant": "mama", "name": "patron", "password": PW})
    patron.put("/api/payments/settings", json={"provider": "fake", "mode": "live", "secret_key": SECRET, "enabled": True})
    c.get("/c/tok")
    assert c.get("/api/client/session").json()["mobile_money"] is True
    db = connect(app.state.db_path)
    db.execute("UPDATE payment_settings SET secret_enc = ?", (SecretsBox(generate_key()).encrypt(SECRET),)); db.commit()
    assert c.get("/api/client/session").json()["mobile_money"] is False                                               # le client ne le voit plus
    assert c.post("/api/orders", json={"lines": [{"item_id": 1, "qty": 1}], "payment": "mobile_money"}).status_code == 400


def test_huge_ids_in_urls_answer_404_never_500(app):
    c = TestClient(app, raise_server_exceptions=False)
    for method, path in [("GET", "/api/orders/99999999999999999999999"),
                         ("POST", "/api/orders/99999999999999999999/cancel")]:
        r = c.request(method, path, headers={"Origin": "http://testserver"})
        assert r.status_code in (401, 403, 404), (path, r.status_code)


def test_kitchen_double_click_does_not_skip_a_step(app):
    c, chef = web(app), login(app, "mama", "chef")
    oid = order(c, "tok-mama")
    assert c.post(f"/api/dev/pay/{oid}").json()["ok"]
    first = chef.post(f"/api/kitchen/{oid}/next?seen=payee")
    second = chef.post(f"/api/kitchen/{oid}/next?seen=payee")
    assert first.status_code == 200 and first.json()["status"] == "en_preparation"
    assert second.status_code == 409
    db = connect(app.state.db_path)
    assert db.execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()[0] == "en_preparation"


def test_hot_queries_use_indexes(app):
    db = connect(app.state.db_path)
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"orders_by_restaurant_status", "orders_by_device", "payments_by_order"} <= names
    plan = " ".join(str(r[3]) for r in db.execute(
        "EXPLAIN QUERY PLAN SELECT id FROM orders WHERE restaurant_id = 1 AND status = 'payee'"))
    assert "orders_by_restaurant_status" in plan


def test_staff_screens_receive_the_restaurant_theme(app):
    me = login(app, "mama", "awa").get("/api/me").json()
    theme = me["restaurant"]["theme"]
    for mode in ("light", "dark"):
        assert {"accent", "accent_fg", "accent_soft"} <= set(theme[mode])
    assert me["restaurant"]["color"] == theme["light"]["accent"]


def test_every_font_the_stylesheets_ask_for_is_served(app):
    """Une faute de frappe dans un url(...) donnerait des polices de repli sans qu'aucune erreur ne se voie."""
    import pathlib, re
    static = pathlib.Path(__file__).resolve().parent.parent / "app" / "static"
    c = web(app)
    wanted = set()
    for css in static.glob("*.css"):
        wanted |= set(re.findall(r"url\(\"?(/static/[^)\"]+)\"?\)", css.read_text(encoding="utf-8")))
    assert any("bricolage" in w for w in wanted) and any("dm-sans" in w for w in wanted)
    for url in sorted(wanted):
        r = c.get(url)
        assert r.status_code == 200, url
        assert "font/woff2" in r.headers["content-type"], (url, r.headers["content-type"])
    assert len(list(static.glob("fonts/LICENSE-*.txt"))) == 2       # la licence libre des polices reste livrée avec elles


def test_fonts_are_allowed_by_the_security_policy_without_opening_it(app):
    csp = web(app).get("/r/mama/caisse").headers["content-security-policy"]
    assert "font-src 'self'" in csp and "fonts.googleapis" not in csp and "https:" not in csp


def test_qr_code_carries_the_restaurant_logo_and_stays_readable(app):
    import io
    from PIL import Image
    patron = login(app, "mama", "patron")
    plain = patron.get("/api/cards/7/qr.png")
    assert plain.status_code == 200 and plain.headers["content-type"] == "image/png"
    assert _upload(patron, "/api/restaurant/logo", RED_LOGO()).status_code == 200
    branded = patron.get("/api/cards/7/qr.png")
    assert branded.status_code == 200 and branded.content != plain.content
    img = Image.open(io.BytesIO(branded.content)).convert("RGB")
    w, h = img.size
    assert img.getpixel((w // 2, h // 2)) == (210, 40, 40)          # le logo est bien au centre
    # la part de surface prise par le logo reste très en deçà de ce que la correction d'erreur absorbe
    from app.images import LOGO_SHARE
    assert LOGO_SHARE ** 2 < 0.06
    # un restaurant ne voit jamais le QR code d'un autre, ni son logo
    other = login(app, "bobo", "patron")
    assert other.get("/api/cards/7/qr.png").content != branded.content


def test_qr_code_with_logo_can_still_be_scanned():
    """Lecture réelle par un décodeur indépendant, y compris après réduction et flou (photo de téléphone)."""
    cv2 = pytest.importorskip("cv2")
    import io
    import numpy as np
    from app.images import qr_png
    url = "https://commande.exemple.com/c/Zk3jQ9vLw2nXr8sTb1YdHc4PfA7mEu5Gq0IoVt6KyN"
    for logo in (RED_LOGO(), _img(shape=(0, 0, 0)), _img("PNG", (400, 160), (20, 60, 160)), None, b"pas une image"):
        arr = cv2.imdecode(np.frombuffer(qr_png(url, logo), np.uint8), cv2.IMREAD_COLOR)
        small = cv2.GaussianBlur(cv2.resize(arr, None, fx=0.4, fy=0.4, interpolation=cv2.INTER_AREA), (3, 3), 0)
        for image in (arr, small):
            assert cv2.QRCodeDetector().detectAndDecode(image)[0] == url


def test_ecran_client_pas_de_mouvement_en_boucle_et_icones_de_plats():
    """Aucun mouvement infini à côté du texte (hors squelette de chargement), et chaque famille de plats a son icône dessinée."""
    import pathlib, re
    static = pathlib.Path(__file__).resolve().parent.parent / "app" / "static"
    css = (static / "client.css").read_text(encoding="utf-8")
    loops = [l for l in css.splitlines() if "infinite" in l and "shimmer" not in l]
    assert not loops, loops                                           # la vapeur de la casserole est fixe
    js = (static / "client.js").read_text(encoding="utf-8")
    icons = set(re.findall(r'^  (\w+): \[', js, re.M))
    families = set(re.findall(r'^  \["(\w+)", "', js, re.M))
    assert families and families <= icons                             # chaque famille pointe vers une icône qui existe
    assert "welcome" in (static / "client.html").read_text(encoding="utf-8")
