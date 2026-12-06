"""Tests de la revue : QR code avec logo, cuisine (409), attaques sur identifiants, corps et concurrence."""
import io
import threading

from fastapi.testclient import TestClient

from app.images import qr_png
from test_flow import ONE, RED_LOGO, _img, _upload, app, cash, connect, fake, login, order, web  # noqa: F401


def test_qr_route_needs_a_staff_session(app):
    # un anonyme ne doit pas pouvoir lire le jeton d'une carte
    assert web(app).get("/api/cards/7/qr.png").status_code == 401


def test_qr_route_with_weird_numbers_never_crashes(app):
    patron = login(app, "mama", "patron")
    c = TestClient(app, raise_server_exceptions=False)
    c.cookies.update(patron.cookies)
    for n in ("-1", "0", "99999999999999999999999", "abc", "7.5", "%00"):
        assert c.get(f"/api/cards/{n}/qr.png").status_code in (404, 422), n


def test_qr_png_survives_trapped_or_huge_logos():
    # un logo piégé ou énorme ne doit jamais casser la génération : on retombe sur un QR code simple
    from PIL import Image
    bomb = io.BytesIO(); Image.new("1", (20000, 20000)).save(bomb, "PNG")
    for logo in (b"", b"\x89PNG\r\n\x1a\n" + b"\0" * 50, b"<svg onload=alert(1)/>", b"0" * 6_000_000, bomb.getvalue(), None):
        out = qr_png("https://x.test/c/abc", logo)
        assert out.startswith(b"\x89PNG")


def test_qr_png_with_one_pixel_and_transparent_logo():
    for logo in (_img(size=(1, 1), shape=(1, 2, 3)), _img(mode="RGBA", size=(300, 20), bg=(0, 0, 0, 0)), _img(size=(4000, 3))):
        assert qr_png("https://x.test/c/abc", logo).startswith(b"\x89PNG")


def test_qr_route_uses_base_url_and_each_card_has_its_own_code(app, monkeypatch):
    monkeypatch.setenv("BASE_URL", "https://resto.test/")
    patron = login(app, "mama", "patron")
    assert patron.post("/api/cards", json={"count": 1}).status_code == 200
    nums = [r[0] for r in connect(app.state.db_path).execute("SELECT number FROM cards WHERE restaurant_id=1 ORDER BY number")]
    a, b = (patron.get(f"/api/cards/{n}/qr.png").content for n in (nums[0], nums[-1]))
    assert a != b


def test_cashier_and_chef_get_the_qr_of_their_own_restaurant_only(app):
    # require() sans rôle = patron seulement : caissier et cuisine ne lisent pas les jetons des cartes
    for who in ("awa", "chef"):
        assert login(app, "mama", who).get("/api/cards/7/qr.png").status_code == 403
    assert login(app, "bobo", "koffi").get("/api/cards/7/qr.png").status_code == 403


def test_logo_deleted_gives_a_plain_qr_again(app):
    patron = login(app, "mama", "patron")
    plain = patron.get("/api/cards/7/qr.png").content
    _upload(patron, "/api/restaurant/logo", RED_LOGO())
    assert patron.get("/api/cards/7/qr.png").content != plain
    patron.delete("/api/restaurant/logo")
    assert patron.get("/api/cards/7/qr.png").content == plain


def test_kitchen_stale_screen_gets_409_and_garbage_seen_is_harmless(app):
    c, chef = web(app), login(app, "mama", "chef")
    oid = order(c, "tok-mama")
    c.post(f"/api/dev/pay/{oid}")
    assert chef.post(f"/api/kitchen/{oid}/next?seen=en_preparation").status_code == 409   # l'écran retardait de l'autre côté
    assert chef.post(f"/api/kitchen/{oid}/next?seen=" + "x" * 5000).status_code == 409
    db = connect(app.state.db_path)
    assert db.execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()[0] == "payee"   # aucune étape sautée


def test_kitchen_next_with_bad_ids_and_wrong_role(app):
    chef, awa = login(app, "mama", "chef"), login(app, "mama", "awa")
    for n in ("-1", "0", "99999999999999999999999"):
        assert chef.post(f"/api/kitchen/{n}/next").status_code in (400, 404)
    assert awa.post("/api/kitchen/1/next").status_code == 403
    assert web(app).post("/api/kitchen/1/next").status_code in (401, 403)


def test_kitchen_concurrent_clicks_advance_exactly_one_step(app):
    c = web(app)
    oid = order(c, "tok-mama")
    c.post(f"/api/dev/pay/{oid}")
    chefs = [login(app, "mama", "chef") for _ in range(6)]
    codes = []
    ts = [threading.Thread(target=lambda ch=ch: codes.append(ch.post(f"/api/kitchen/{oid}/next?seen=payee").status_code)) for ch in chefs]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert sorted(codes) == [200] + [409] * 5


def test_concurrent_cash_receive_credits_one_cashier_only(app):
    oid = order(web(app), "tok-mama")
    cashiers = [login(app, "mama", "awa") for _ in range(5)]
    res = []
    ts = [threading.Thread(target=lambda c=c: res.append(c.post(f"/api/cashier/{oid}/receive").status_code)) for c in cashiers]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert res.count(200) <= 1 or all(r in (200, 409) for r in res)
    assert all(r < 500 for r in res)
    db = connect(app.state.db_path)
    assert db.execute("SELECT COUNT(*) FROM payments WHERE order_id=? AND status='paid'", (oid,)).fetchone()[0] <= 1


def test_double_dev_payment_settles_once(app):
    c = web(app)
    oid = order(c, "tok-mama", pay="mobile_money")
    codes = []
    ts = [threading.Thread(target=lambda: codes.append(c.post(f"/api/dev/pay/{oid}").status_code)) for _ in range(5)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert all(x < 500 for x in codes)
    db = connect(app.state.db_path)
    assert db.execute("SELECT COUNT(*) FROM payments WHERE order_id=? AND status IN ('paid','succeeded')", (oid,)).fetchone()[0] <= 1


def test_order_limits_and_garbage(app):
    c = web(app)
    c.get("/c/tok-mama")
    bad = [{"lines": [{"item_id": 1, "qty": 21}], "payment": "cash"},
           {"lines": [{"item_id": 1, "qty": 0}], "payment": "cash"},
           {"lines": [{"item_id": 1, "qty": -1}], "payment": "cash"},
           {"lines": [{"item_id": -1, "qty": 1}], "payment": "cash"},
           {"lines": [{"item_id": 10**30, "qty": 1}], "payment": "cash"},
           {"lines": [], "payment": "cash"},
           {"lines": [{"item_id": 1, "qty": 1}] * 500, "payment": "cash"},
           {}]
    for body in bad:
        assert c.post("/api/orders", json=body).status_code in (400, 404, 413, 422), body
    assert c.post("/api/orders", content=b"").status_code in (400, 415, 422)
    assert c.post("/api/orders", content=b"x" * 200_000, headers={"Content-Type": "application/json"}).status_code == 413


def test_script_in_a_dish_name_is_stored_as_text_and_limits_hold(app):
    patron = login(app, "mama", "patron")
    r = patron.post("/api/menu/items", json={"name": "<script>alert(1)</script>", "price": 1000})
    assert r.status_code == 200
    assert "<script>" in str(patron.get("/api/menu/items").json())   # stocké tel quel, affiché par textContent
    assert patron.post("/api/menu/items", json={"name": "a", "price": 0}).status_code == 200   # limites basses acceptées
    for body in ({"name": "a" * 10_000, "price": 1000}, {"name": "ok", "price": -5},
                 {"name": "", "price": 100}, {"name": "ok", "price": 10**30}):
        assert patron.post("/api/menu/items", json=body).status_code in (400, 422), body


def test_staff_pages_never_carry_inline_script(app):
    c = web(app)
    for page in ("/", "/cuisine", "/caisse", "/cartes", "/menu", "/restaurant", "/historique"):
        r = c.get(page)
        if r.status_code == 200 and "text/html" in r.headers.get("content-type", ""):
            import re
            assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", r.text), page


def test_many_failed_logins_with_invented_names_do_not_break_login(app):
    # sert le nettoyage des compteurs en mémoire : le seuil de 2000 est franchi sans erreur
    c = TestClient(app, raise_server_exceptions=False)
    codes = {c.post("/api/login", json={"restaurant": "mama", "name": f"n{i}", "password": "x"}).status_code for i in range(25)}
    assert codes <= {401, 429}
    assert login(app, "mama", "awa")   # un vrai compte n'est pas pénalisé par les faux noms (sauf blocage par IP)


def test_empty_and_oversized_login_bodies(app):
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/login", content=b"").status_code in (400, 415, 422)
    assert c.post("/api/login", json={}).status_code == 422
    assert c.post("/api/login", content=b"x" * 300_000, headers={"Content-Type": "application/json"}).status_code == 413
    assert c.post("/api/login", json={"restaurant": "mama", "name": "a" * 10_000, "password": "p" * 10_000}).status_code in (401, 422, 429)


def test_migration_4_indexes_are_created_on_an_old_database(tmp_path):
    from app import db as dbmod
    p = str(tmp_path / "old.db")
    d = connect(p)
    dbmod.init_db(d)
    d.execute("DROP INDEX orders_by_device"); d.execute("DELETE FROM schema_migrations WHERE version = 4") if _has(d, "schema_migrations") else None
    d.commit()
    dbmod.init_db(connect(p))   # relancer ne doit rien casser
    names = {r[0] for r in connect(p).execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "orders_by_restaurant_status" in names


def _has(d, table):
    return d.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone() is not None


def test_free_dish_does_not_open_a_zero_amount_mobile_money_payment(app):
    # montant 0 : ne doit ni planter ni envoyer une commande en cuisine sans paiement vérifié
    patron = login(app, "mama", "patron")
    iid = patron.post("/api/menu/items", json={"name": "Eau", "price": 0}).json().get("id")
    c = web(app)
    c.get("/c/tok-mama")
    r = TestClient(app, raise_server_exceptions=False)
    r.cookies.update(c.cookies)
    resp = r.post("/api/orders", json={"lines": [{"item_id": iid, "qty": 1}], "payment": "mobile_money"})
    assert resp.status_code < 500
    assert login(app, "mama", "chef").get("/api/kitchen").json() == []


# --- Développeur : verrouillage des comptes, compteurs en mémoire, concurrence --------------------------------

def _from(app, ip):
    """Un navigateur qui arrive d'une adresse donnée."""
    return TestClient(app, base_url="http://testserver", client=(ip, 50000))


def _try(c, name="awa", password="faux", restaurant="mama"):
    return c.post("/api/login", json={"restaurant": restaurant, "name": name, "password": password}).status_code


def test_a_stranger_cannot_lock_the_owner_out_of_his_account(app):
    from test_flow import PW
    attacker = _from(app, "203.0.113.9")
    assert [_try(attacker) for _ in range(5)] == [401] * 5
    assert _try(attacker) == 429                                  # l'adresse de l'attaquant est bloquée pour ce compte
    assert _try(attacker, password=PW) == 429                     # même avec le bon mot de passe, depuis cette adresse
    owner = _from(app, "198.51.100.4")                            # le vrai propriétaire, depuis une autre adresse
    assert _try(owner, password=PW) == 200                        # n'est pas bloqué
    assert _try(owner, name="chef", password=PW) == 200           # et les autres comptes de l'attaquant non plus


def test_a_account_is_capped_across_all_addresses(app):
    from test_flow import PW
    for i in range(20):                                           # une tentative chacune : aucune adresse n'est bloquée
        assert _try(_from(app, f"192.0.2.{i + 1}")) == 401
    late = _from(app, "198.51.100.77")
    assert _try(late, password=PW) == 429                         # plafond du compte atteint : on freine la force brute
    assert _try(late, name="chef", password=PW) == 200            # les autres comptes ne sont pas touchés


def test_the_failure_counter_restarts_from_zero_after_a_block_ends(app, monkeypatch):
    import time as _t
    real = _t.time
    c = _from(app, "203.0.113.9")
    assert [_try(c) for _ in range(5)] == [401] * 5 and _try(c) == 429
    monkeypatch.setattr(_t, "time", lambda: real() + 301)         # le blocage de 5 minutes est fini
    assert [_try(c) for _ in range(5)] == [401] * 5               # 5 nouveaux essais avant un nouveau blocage (et non 1)
    assert _try(c) == 429


def test_counters_are_pruned_by_age_of_last_activity(app, monkeypatch):
    import time as _t
    import app.main as m
    real = _t.time
    monkeypatch.setattr(m, "PRUNE_AT", 5)
    counters = app.state.counters
    victim = _from(app, "203.0.113.9")
    assert [_try(victim) for _ in range(5)] == [401] * 5          # compteur actif : bloqué
    for i in range(6):
        _try(_from(app, f"192.0.2.{i + 1}"), name=f"inconnu{i}")
    assert any(k[:2] == ("mama", "awa") for k in counters["failures"])   # un compteur actif n'est jamais effacé
    assert _try(victim) == 429
    monkeypatch.setattr(_t, "time", lambda: real() + 1200)        # tout est devenu ancien
    _try(_from(app, "198.51.100.1"), name="autre")
    assert len(counters["failures"]) + len(counters["ip_failures"]) + len(counters["account_failures"]) <= 3


def test_unknown_restaurants_are_not_counted_by_the_webhook_limit(app, monkeypatch):
    c = web(app)
    for i in range(50):
        assert c.post(f"/api/payments/webhook/inconnu{i}", json={"id": "x"}).status_code == 404
    assert app.state.counters["wh_hits"] == {}
    c.post("/api/payments/webhook/mama", json={"id": "x"})
    assert list(app.state.counters["wh_hits"]) == ["mama"]


def test_wh_hits_are_included_in_the_pruning_threshold(app, monkeypatch):
    import time as _t
    import app.main as m
    real = _t.time
    c = web(app)
    c.post("/api/payments/webhook/mama", json={"id": "x"})
    monkeypatch.setattr(m, "PRUNE_AT", 1)
    monkeypatch.setattr(_t, "time", lambda: real() + 120)
    c.post("/api/payments/webhook/bobo", json={"id": "x"})
    assert list(app.state.counters["wh_hits"]) == ["bobo"]


def test_a_stale_check_cannot_turn_a_paid_payment_into_an_orphan(app, fake):
    # le webhook règle la commande PENDANT qu'une vérification déjà lancée (état périmé) attend la réponse du service
    from test_flow import _pay_flow
    c, oid, ref = _pay_flow(app, fake)
    fake.approve(ref)
    original, state = fake.fetch_status, {"first": True}

    def slow_fetch(secret, reference):
        st = original(secret, reference)
        if state["first"]:
            state["first"] = False
            assert web(app).post("/api/payments/webhook/mama", json={"id": ref}).json() == {"status": "paid"}
        return st
    fake.fetch_status = slow_fetch
    assert c.get(f"/api/orders/{oid}").json()["status"] == "payee"
    db = connect(app.state.db_path)
    assert db.execute("SELECT status FROM payments WHERE order_id=?", (oid,)).fetchone()[0] == "paid"
    assert db.execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()[0] == "payee"


def test_an_undone_cash_receipt_cannot_be_settled_by_a_late_code(app, monkeypatch):
    # le caissier annule l'encaissement juste après que le serveur a lu la commande et vérifié le code
    import app.main as m
    awa, c = login(app, "mama", "awa"), web(app)
    oid = order(c, "tok-mama")
    code = awa.post(f"/api/cashier/{oid}/receive").json()["code"]

    class Hooked:
        def __getattr__(self, name):
            return getattr(re_module, name)

        def sub(self, *a, **k):
            out = re_module.sub(*a, **k)
            d = connect(app.state.db_path)
            d.execute("UPDATE orders SET cash_received_by=NULL, cash_received_at=NULL, cash_code=NULL WHERE id=?", (oid,))
            d.commit()
            return out
    re_module = m.re
    monkeypatch.setattr(m, "re", Hooked())
    assert c.post(f"/api/orders/{oid}/confirm-cash", json={"code": code}).status_code == 400
    monkeypatch.undo()
    assert connect(app.state.db_path).execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()[0] == "en_attente_paiement"
    assert login(app, "mama", "chef").get("/api/kitchen").json() == []


def test_a_card_cannot_collect_unlimited_pending_orders_by_changing_cookies(app, monkeypatch):
    import app.main as m
    monkeypatch.setattr(m, "MAX_PENDING_PER_CARD", 4)
    codes = []
    for _ in range(6):                                            # chaque « téléphone » a un cookie sid neuf
        c = web(app)
        c.get("/c/tok-mama")
        codes.append(c.post("/api/orders", json=ONE))
    assert [r.status_code for r in codes] == [200] * 4 + [429] * 2
    assert "carte" in codes[-1].json()["detail"] and "personnel" in codes[-1].json()["detail"]
    other = web(app)
    other.get("/c/tok-bobo")                                      # l'autre restaurant n'est pas touché
    bobo_item = connect(app.state.db_path).execute("SELECT MIN(id) FROM menu_items WHERE restaurant_id=2").fetchone()[0]
    assert other.post("/api/orders", json={**ONE, "lines": [{"item_id": bobo_item, "qty": 1}]}).status_code == 200


def test_a_restaurant_cannot_collect_unlimited_pending_orders(app, monkeypatch):
    import app.main as m
    monkeypatch.setattr(m, "MAX_PENDING_PER_RESTAURANT", 3)
    ok = []
    for _ in range(5):
        c = web(app)
        c.get("/c/tok-mama")
        ok.append(c.post("/api/orders", json=ONE).status_code)
    assert ok == [200] * 3 + [429] * 2


# --- Écrans du personnel : exécutés avec Node (ignorés si Node n'est pas installé) -----------------------------

def _node(script: str) -> str:
    import shutil
    import subprocess
    if not shutil.which("node"):
        import pytest
        pytest.skip("Node n'est pas installé")
    return subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=30).stdout


def _js_between(path, start, end):
    import json
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "app" / "static" / path).read_text()
    return json.dumps(src[src.index(start):src.index(end)])


def test_a_tampered_saved_theme_never_reaches_the_stylesheet():
    code = _js_between("staff.js", "// Ce qui vient du navigateur", "function applyBrand")
    out = _node("""
      const styles = {};
      global.document = {getElementById: () => styles.s, head: {append: (e) => { styles.s = e; }}};
      global.el = (tag) => ({tag});
      eval(%s);
      const good = {accent: '#0a7a3c', accent_fg: '#ffffff', accent_soft: '#E6F4EC'};
      setTheme({light: good, dark: good});
      console.log(styles.s.textContent.includes('--accent:#0a7a3c'));
      styles.s = undefined;
      for (const bad of [{accent: 'red;}body{display:none', accent_fg: '#fff', accent_soft: '#fff'}, {accent: '#12345', accent_fg: '#ffffff', accent_soft: '#ffffff'},
                         {accent: 1, accent_fg: '#ffffff', accent_soft: '#ffffff'}, null, 'x', {}]) {
        setTheme({light: bad, dark: good}); setTheme({light: good, dark: bad}); setTheme(bad);
      }
      console.log(styles.s === undefined);
    """ % code)
    assert out.split() == ["true", "true"]


def test_the_kitchen_hides_a_409_but_shows_every_other_error():
    code = _js_between("cuisine.js", "async function advance", "function ticket")
    out = _node("""
      const notes = []; let loads = 0, status;
      global.alert_note = (t) => notes.push(t);
      global.load = async () => { loads++; };
      global.api = async () => { const e = new Error('message du serveur'); e.status = status; throw e; };
      eval(%s);
      (async () => {
        for (status of [409, 401, undefined, 500]) { const btn = {}; await advance(1, btn, 'payee'); console.log(status, btn.disabled, loads); }
      })();
    """ % code).split("\n")
    assert out[0] == "409 false 1"        # 409 : l'écran est rechargé
    assert out[1] == "401 false 1" and out[2] == "undefined false 1" and out[3] == "500 false 1"   # autres erreurs : pas de rechargement muet


def test_api_errors_carry_the_http_status():
    code = _js_between("staff.js", "async function api(", "// Changer SON mot de passe")
    out = _node("""
      global.fetch = async () => ({status: 409, ok: false, statusText: 'Conflict', json: async () => ({detail: 'déjà avancé'}), clone() { return this; }});
      eval(%s);
      api('/x').catch((e) => console.log(e.status, e.message));
    """ % code)
    assert out.strip() == "409 déjà avancé"


# --- Limites des corps de requête ------------------------------------------------------------------------------

def test_login_fields_have_a_length_limit(app):
    c = web(app)
    for body in ({"restaurant": "r" * 41, "name": "awa", "password": "x"}, {"restaurant": "mama", "name": "a" * 81, "password": "x"},
                 {"restaurant": "mama", "name": "awa", "password": "p" * 201}):
        assert c.post("/api/login", json=body).status_code == 422, body[next(iter(body))][:5]
    assert c.post("/api/login", json={"restaurant": "r" * 40, "name": "a" * 80, "password": "p" * 200}).status_code == 401


def test_huge_ids_in_a_body_give_a_clear_422_not_a_404(app):
    patron, c = login(app, "mama", "patron"), web(app)
    c.get("/c/tok-mama")
    big = 2**31 + 1
    assert c.post("/api/orders", json={"lines": [{"item_id": big, "qty": 1}], "payment": "cash"}).status_code == 422
    assert patron.post("/api/menu/items", json={"name": "x", "price": 1, "category_id": big}).status_code == 422
    assert patron.patch("/api/menu/items/1", json={"category_id": big}).status_code == 422
    assert patron.put("/api/menu/categories/order", json={"ids": [1, big]}).status_code == 422
    assert patron.put("/api/menu/categories/order", json={"ids": [1, 2**31]}).status_code != 422   # la limite elle-même passe
    assert patron.get(f"/api/cards/{10**30}/qr.png").status_code == 404   # dans l'URL : introuvable


def test_qr_png_survives_a_decompression_bomb_raised_after_opening(monkeypatch):
    from PIL import Image
    from app import images

    def bomb(data):
        raise Image.DecompressionBombError("trop grande")
    monkeypatch.setattr(images, "_open", bomb)
    assert images.qr_png("https://x.test/c/abc", b"n'importe quoi").startswith(b"\x89PNG")


def test_migration_4_on_a_version_3_database_keeps_the_data_and_adds_the_indexes(tmp_path):
    import sqlite3

    from app import db as dbmod
    p = str(tmp_path / "v3.db")
    first = connect(p)
    dbmod.init_db(first)
    # on remet la base dans l'état de la version 3 : sans les index de la migration 4, version 4 oubliée
    for name in ("orders_by_restaurant_status", "orders_by_device", "order_items_by_order", "payments_by_order",
                 "payments_by_restaurant_status", "sessions_by_user"):
        first.execute(f"DROP INDEX IF EXISTS {name}")
    first.execute("DELETE FROM schema_migrations WHERE version = 4")
    first.execute("INSERT INTO restaurants(id, slug, name) VALUES (1, 'mama', 'Mama')")
    first.execute("INSERT INTO cards(restaurant_id, number, token) VALUES (1, 7, 'tok')")
    first.execute("INSERT INTO menu_items(restaurant_id, name, price) VALUES (1, 'Riz', 1500)")
    first.execute("INSERT INTO orders(restaurant_id, card_number, device_id, total, pay_choice) VALUES (1, 7, 'sid', 1500, 'cash')")
    first.execute("INSERT INTO order_items(order_id, item_id, name, price, qty) VALUES (1, 1, 'Riz', 1500, 1)")
    first.commit()
    before = {t: first.execute(f"SELECT * FROM {t}").fetchall() for t in ("restaurants", "cards", "menu_items", "orders", "order_items")}
    before = {t: [tuple(r) for r in rows] for t, rows in before.items()}
    assert dbmod.schema_version(first) == 3
    assert not [r for r in first.execute("PRAGMA index_list(orders)") if r[1].startswith("orders_by_")]

    migrated = connect(p)
    dbmod.init_db(migrated)
    assert {r[1] for r in migrated.execute("PRAGMA index_list(payments)")} >= {"payments_by_order", "payments_by_restaurant_status"}
    assert "sessions_by_user" in {r[1] for r in migrated.execute("PRAGMA index_list(sessions)")}
    assert dbmod.schema_version(migrated) == 4
    index_names = {r[1] for r in migrated.execute("PRAGMA index_list(orders)")}
    assert {"orders_by_restaurant_status", "orders_by_device"} <= index_names
    for t, rows in before.items():                                   # aucune ligne perdue ni modifiée
        assert [tuple(r) for r in migrated.execute(f"SELECT * FROM {t}")] == rows, t
    assert any(f.startswith("v3.db.avant-migration-4-") for f in __import__("os").listdir(tmp_path))   # copie de sécurité faite
    assert sqlite3.connect(p).execute("PRAGMA integrity_check").fetchone()[0] == "ok"
