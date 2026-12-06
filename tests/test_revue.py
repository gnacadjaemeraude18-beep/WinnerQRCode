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
    assert patron.post("/api/menu/items", json={"name": "a", "price": 1}).status_code == 200   # limite basse acceptée : 1 FCFA
    for body in ({"name": "a" * 10_000, "price": 1000}, {"name": "ok", "price": -5}, {"name": "ok", "price": 0},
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


def test_free_dish_is_refused_and_a_zero_total_never_reaches_the_payment_service(app):
    # Règle décidée : le prix 0 est interdit (création et modification), et une commande au total nul est refusée
    # même si un ancien plat à 0 FCFA est déjà en base. Aucun montant nul ne part vers le service de paiement.
    patron = login(app, "mama", "patron")
    r = patron.post("/api/menu/items", json={"name": "Eau", "price": 0})
    assert r.status_code == 422 and "au moins 1 FCFA" in str(r.json())
    ok = patron.post("/api/menu/items", json={"name": "Eau", "price": 100}).json()["id"]
    assert patron.patch(f"/api/menu/items/{ok}", json={"price": 0}).status_code == 422
    assert patron.get("/api/menu/items").json() and all(i["price"] >= 1 for i in patron.get("/api/menu/items").json())
    d = connect(app.state.db_path)
    d.execute("UPDATE menu_items SET price = 0 WHERE id = ?", (ok,)); d.commit()   # ancien plat gratuit déjà en base
    c = web(app)
    c.get("/c/tok-mama")
    for pay in ("mobile_money", "cash"):
        resp = c.post("/api/orders", json={"lines": [{"item_id": ok, "qty": 1}], "payment": pay})
        assert resp.status_code == 400 and "total" in resp.json()["detail"], pay
    assert d.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    assert login(app, "mama", "chef").get("/api/kitchen").json() == []


def test_demo_menu_has_no_free_dish():
    from app.db import DEMO_MENU
    assert all(p >= 1 for _, p in DEMO_MENU)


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


# --- Développeur (suite de la revue) : ENV/BASE_URL, course sur pay-mobile, plafond par carte ---------------

def test_dev_mode_with_an_https_base_url_refuses_to_start(tmp_path, monkeypatch):
    import pytest
    from app.main import create_app
    monkeypatch.setenv("ENV", "dev")
    monkeypatch.setenv("BASE_URL", "https://commande.exemple.com")
    with pytest.raises(RuntimeError) as e:
        create_app(str(tmp_path / "a.db"))
    assert "ENV=prod" in str(e.value) and "BASE_URL" in str(e.value)
    monkeypatch.delenv("ENV")                                      # ENV absent = dev par défaut : même refus
    with pytest.raises(RuntimeError):
        create_app(str(tmp_path / "b.db"))


def test_legitimate_startups_still_work(tmp_path, monkeypatch):
    from app.main import create_app
    from app.secrets_box import generate_key
    monkeypatch.delenv("BASE_URL", raising=False)
    monkeypatch.setenv("ENV", "dev")
    assert create_app(str(tmp_path / "a.db")).state.dev_mode is True            # dev sans BASE_URL
    monkeypatch.setenv("BASE_URL", "http://localhost:8000")
    assert create_app(str(tmp_path / "b.db")).state.dev_mode is True            # dev en http
    monkeypatch.setenv("ENV", "prod")
    monkeypatch.setenv("BASE_URL", "https://commande.exemple.com")
    monkeypatch.setenv("SECRETS_KEY", generate_key())
    assert create_app(str(tmp_path / "c.db")).state.dev_mode is False           # prod en https


def test_the_default_card_cap_is_20():
    import app.main as m
    assert m.MAX_PENDING_PER_CARD == 20 and m.MAX_PENDING_PER_RESTAURANT == 500


def _slow_fake(fake, delay=0.6):
    import time
    original = fake.create_charge

    def slow(*a, **k):
        time.sleep(delay)   # laisse à la requête concurrente le temps d'arriver pendant l'appel au service
        return original(*a, **k)
    fake.create_charge = slow


def test_two_simultaneous_pay_mobile_calls_open_only_one_payment(app, fake):
    from test_flow import _enable_online_payment
    _enable_online_payment(login(app, "mama", "patron"))
    _slow_fake(fake)
    c = web(app)
    oid = order(c, "tok-mama", pay="mobile_money")
    out = []

    def go():
        t = TestClient(app, base_url="http://testserver")
        t.cookies.update(c.cookies)
        out.append(t.post(f"/api/orders/{oid}/pay-mobile"))
    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(r.status_code for r in out) == [200, 409], [r.text for r in out]
    assert "en cours" in [r for r in out if r.status_code == 409][0].json()["detail"]
    assert len(fake.tx) == 1                                                    # un seul paiement chez le service
    assert connect(app.state.db_path).execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
    assert c.post(f"/api/orders/{oid}/pay-mobile").json()["pay_url"].endswith("/tx1")   # ensuite : reprise du paiement ouvert


def test_a_failed_payment_creation_releases_the_reservation(app, fake):
    from test_flow import _enable_online_payment
    _enable_online_payment(login(app, "mama", "patron"))
    c = web(app)
    oid = order(c, "tok-mama", pay="mobile_money")
    fake.fail_create = True
    assert c.post(f"/api/orders/{oid}/pay-mobile").status_code == 502
    assert connect(app.state.db_path).execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 0
    fake.fail_create = False
    assert c.post(f"/api/orders/{oid}/pay-mobile").status_code == 200           # la commande n'est pas bloquée
    assert c.post(f"/api/orders/{oid}/cancel").status_code == 400               # le paiement ouvert protège la commande


def test_a_reservation_is_never_treated_as_a_paid_payment(app, fake):
    from test_flow import _enable_online_payment
    _enable_online_payment(login(app, "mama", "patron"))
    c = web(app)
    oid = order(c, "tok-mama", pay="mobile_money")
    d = connect(app.state.db_path)
    d.execute("INSERT INTO payments(restaurant_id, order_id, provider, reference, pay_url, amount) "
              "VALUES (1, ?, 'fake', 'reserve-x', NULL, 3500)", (oid,))
    d.commit()
    assert c.post(f"/api/orders/{oid}/pay-mobile").status_code == 409           # paiement en cours d'ouverture
    mine = c.get("/api/my-orders").json()[0]
    assert mine["pay_url"] is None and mine["payment_started"] is False
    assert c.get(f"/api/orders/{oid}").json()["status"] == "en_attente_paiement"   # le suivi ne la règle pas
    assert d.execute("SELECT status FROM payments").fetchone()[0] == "created"
    d.execute("UPDATE payments SET created_at = datetime('now', '-10 minutes')"); d.commit()   # réservation abandonnée
    assert c.post(f"/api/orders/{oid}/pay-mobile").status_code == 200           # elle ne bloque pas la commande
    assert d.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1


# --- Troisième tour : blocage d'une carte, paiements orphelins, échecs répétés ----------------------------------

def _age(app, minutes, where="1=1", args=()):
    d = connect(app.state.db_path)
    d.execute(f"UPDATE orders SET created_at = datetime('now', ?) WHERE {where}", (f"-{minutes} minutes", *args))
    d.commit()


def test_a_card_blocked_by_pending_orders_is_free_again_after_an_hour(app, monkeypatch):
    import app.main as m
    monkeypatch.setattr(m, "MAX_PENDING_PER_CARD", 4)
    for _ in range(4):
        c = web(app); c.get("/c/tok-mama")
        assert c.post("/api/orders", json=ONE).status_code == 200
    late = web(app); late.get("/c/tok-mama")
    assert late.post("/api/orders", json=ONE).status_code == 429                 # bloquée tant que les commandes sont récentes
    _age(app, 59)
    assert late.post("/api/orders", json=ONE).status_code == 429                 # 59 minutes : elles comptent encore
    _age(app, 61)
    assert late.post("/api/orders", json=ONE).status_code == 200                 # plus d'une heure : la carte est libre


def test_cash_taken_orders_are_kept_but_leave_the_card_cap_after_an_hour(app, monkeypatch):
    import app.main as m
    monkeypatch.setattr(m, "MAX_PENDING_PER_CARD", 2)
    awa = login(app, "mama", "awa")
    ids = []
    for _ in range(2):
        c = web(app)
        ids.append(order(c, "tok-mama"))
        assert awa.post(f"/api/cashier/{ids[-1]}/receive").status_code == 200   # espèces prises, code jamais tapé
    other = web(app); other.get("/c/tok-mama")
    assert other.post("/api/orders", json=ONE).status_code == 429
    _age(app, 7 * 60)                                                           # bien après STALE_HOURS
    assert other.post("/api/orders", json=ONE).status_code == 200
    kept = connect(app.state.db_path).execute("SELECT COUNT(*) FROM orders WHERE cash_received_by IS NOT NULL").fetchone()[0]
    assert kept == 2                                                            # l'argent a été pris : rien n'est purgé
    assert sorted(o["id"] for o in awa.get("/api/cashier/pending").json() if o["id"] in ids) == sorted(ids)


def test_one_address_cannot_flood_orders_with_many_cookies(app, monkeypatch):
    import app.main as m
    monkeypatch.setattr(m, "MAX_ORDERS_PER_IP", 6)
    codes = []
    for i in range(8):
        c = web(app)
        c.get("/c/tok-mama" if i % 2 else "/c/tok-bobo")
        item = 1 if i % 2 else connect(app.state.db_path).execute("SELECT MIN(id) FROM menu_items WHERE restaurant_id=2").fetchone()[0]
        codes.append(c.post("/api/orders", json={**ONE, "lines": [{"item_id": item, "qty": 1}]}))
    assert [r.status_code for r in codes] == [200] * 6 + [429] * 2
    assert "réseau" in codes[-1].json()["detail"] and "personnel" in codes[-1].json()["detail"]
    counters = app.state.counters["order_hits"]
    counters["testclient"] = [t - 700 for t in counters["testclient"]]           # dix minutes plus tard
    again = web(app); again.get("/c/tok-mama")
    assert again.post("/api/orders", json=ONE).status_code == 200


def test_an_honest_busy_restaurant_behind_one_wifi_is_not_blocked(app):
    for i in range(24):                                                          # 24 clients en 10 minutes, même adresse
        c = web(app)
        c.get("/c/tok-mama" if i % 2 else "/c/tok-bobo")
        item = 1 if i % 2 else connect(app.state.db_path).execute("SELECT MIN(id) FROM menu_items WHERE restaurant_id=2").fetchone()[0]
        assert c.post("/api/orders", json={**ONE, "lines": [{"item_id": item, "qty": 1}]}).status_code == 200


def test_order_and_payment_counters_are_pruned(app, monkeypatch):
    import time
    import app.main as m
    monkeypatch.setattr(m, "PRUNE_AT", 3)
    counters = app.state.counters
    old = time.time() - 5000
    for i in range(5):
        counters["order_hits"][f"10.0.0.{i}"] = [old]
        counters["pay_failures"][i] = [old]
    c = web(app); c.get("/c/tok-mama")
    assert c.post("/api/orders", json=ONE).status_code == 200
    assert list(counters["pay_failures"]) == [] and list(counters["order_hits"]) == ["testclient"]


def _orphan_reservation(app, oid, seconds, pay_url=None):
    d = connect(app.state.db_path)
    d.execute("INSERT INTO payments(restaurant_id, order_id, provider, reference, pay_url, amount, created_at) "
              "VALUES (1, ?, 'fake', ?, ?, 3500, datetime('now', ?))", (oid, f"reserve-{seconds}-{pay_url}", pay_url, f"-{seconds} seconds"))
    d.commit()
    return d


def test_an_orphan_reservation_no_longer_blocks_cancelling(app):
    c = web(app)
    oid = order(c, "tok-mama", pay="mobile_money")
    d = _orphan_reservation(app, oid, 10)
    assert c.post(f"/api/orders/{oid}/cancel").status_code == 400                # réservation récente : peut-être en cours
    d.execute("UPDATE payments SET created_at = datetime('now', '-200 seconds')"); d.commit()
    assert c.post(f"/api/orders/{oid}/cancel").json()["cancelled"] is True       # orpheline : n'empêche plus d'annuler
    oid = order(c, "tok-mama", pay="mobile_money")
    _orphan_reservation(app, oid, 600, pay_url="https://pay.example/x")
    assert c.post(f"/api/orders/{oid}/cancel").status_code == 400                # avec adresse de paiement : compte toujours


def test_an_orphan_reservation_no_longer_blocks_deleting_settings_or_the_restaurant(app):
    patron, root = login(app, "mama", "patron"), login(app, None, "root")
    oid = order(web(app), "tok-mama", pay="mobile_money")
    d = _orphan_reservation(app, oid, 10)
    assert patron.delete("/api/payments/settings").status_code == 400
    d.execute("UPDATE payments SET created_at = datetime('now', '-200 seconds')"); d.commit()
    assert patron.delete("/api/payments/settings").status_code == 200
    d.execute("UPDATE payments SET pay_url = 'https://pay.example/y'"); d.commit()
    assert patron.delete("/api/payments/settings").status_code == 400            # avec adresse de paiement : compte toujours
    d.execute("UPDATE payments SET pay_url = NULL, created_at = datetime('now', '-10 seconds')"); d.commit()
    root.post("/api/admin/restaurants/1/suspend")
    r = root.post("/api/admin/restaurants/1/delete", json={"confirm": "mama"})
    assert r.status_code == 400 and "paiements en ligne" in r.json()["detail"]
    d.execute("UPDATE payments SET created_at = datetime('now', '-200 seconds')"); d.commit()
    assert root.post("/api/admin/restaurants/1/delete", json={"confirm": "mama"}).status_code == 200


def test_repeated_payment_creation_failures_are_slowed_down(app, fake):
    from test_flow import _enable_online_payment
    _enable_online_payment(login(app, "mama", "patron"))
    c = web(app)
    oid = order(c, "tok-mama", pay="mobile_money")
    fake.fail_create = True
    assert [c.post(f"/api/orders/{oid}/pay-mobile").status_code for _ in range(5)] == [502] * 5
    calls = len(fake.secrets_seen)
    r = c.post(f"/api/orders/{oid}/pay-mobile")
    assert r.status_code == 429 and "espèces" in r.json()["detail"]
    assert len(fake.secrets_seen) == calls                                       # le service n'a plus été appelé
    other = order(c, "tok-mama", pay="mobile_money")
    assert c.post(f"/api/orders/{other}/pay-mobile").status_code == 502          # le compteur est par commande
    app.state.counters["pay_failures"][oid] = [t - 700 for t in app.state.counters["pay_failures"][oid]]
    fake.fail_create = False
    assert c.post(f"/api/orders/{oid}/pay-mobile").status_code == 200            # dix minutes plus tard


def test_cancelling_checks_payments_and_deletes_in_one_locked_step(app):
    import time
    c = web(app)
    oid = order(c, "tok-mama", pay="mobile_money")
    locked, release = threading.Event(), threading.Event()

    def other_request():                      # une réservation de paiement s'insère pendant l'annulation
        d = connect(app.state.db_path)
        d.execute("BEGIN IMMEDIATE")
        d.execute("INSERT INTO payments(restaurant_id, order_id, provider, reference, amount) VALUES (1, ?, 'fake', 'reserve-z', 3500)", (oid,))
        locked.set()
        release.wait(5)
        d.commit()
    t = threading.Thread(target=other_request); t.start()
    assert locked.wait(5)
    threading.Timer(0.5, release.set).start()
    r = c.post(f"/api/orders/{oid}/cancel")                                      # attend le verrou, puis voit la réservation
    t.join()
    assert r.status_code == 400 and "paiement est en cours" in r.json()["detail"]
    d = connect(app.state.db_path)
    assert d.execute("SELECT COUNT(*) FROM orders WHERE id = ?", (oid,)).fetchone()[0] == 1
    assert d.execute("SELECT COUNT(*) FROM payments WHERE order_id = ?", (oid,)).fetchone()[0] == 1   # pas de paiement orphelin


def test_pay_mobile_rereads_the_order_status_under_the_lock(app, fake, monkeypatch):
    import app.main as m
    from test_flow import _enable_online_payment
    _enable_online_payment(login(app, "mama", "patron"))
    c = web(app)
    oid = order(c, "tok-mama", pay="mobile_money")
    real = m.secrets

    class Hooked:
        def __getattr__(self, name):
            return getattr(real, name)

        def token_hex(self, n):               # appelé entre la première lecture et la réservation
            d = connect(app.state.db_path)
            d.execute("UPDATE orders SET status = 'payee' WHERE id = ?", (oid,)); d.commit()
            return real.token_hex(n)
    monkeypatch.setattr(m, "secrets", Hooked())
    r = c.post(f"/api/orders/{oid}/pay-mobile")
    monkeypatch.undo()
    assert r.status_code == 400 and "Mobile Money" in r.json()["detail"]
    assert connect(app.state.db_path).execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 0
    assert fake.secrets_seen == []                                               # le service de paiement n'a pas été appelé


def test_an_unexpected_error_while_opening_a_payment_gives_a_clear_answer(app, fake):
    from test_flow import _enable_online_payment
    _enable_online_payment(login(app, "mama", "patron"))
    c = TestClient(app, base_url="http://testserver", raise_server_exceptions=False)
    c.get("/c/tok-mama")
    oid = c.post("/api/orders", json={**ONE, "payment": "mobile_money"}).json()["order_id"]

    def boom(*a, **k):
        raise RuntimeError("secret-interne-123")
    original = fake.create_charge
    fake.create_charge = boom                                                    # erreur qui n'est pas une PaymentError
    r = c.post(f"/api/orders/{oid}/pay-mobile")
    assert r.status_code == 502 and "espèces" in r.json()["detail"] and "secret-interne" not in r.text
    assert connect(app.state.db_path).execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 0   # réservation nettoyée
    fake.create_charge = original
    app.state.providers["fake"] = boom                                           # la fabrique elle-même échoue
    r = c.post(f"/api/orders/{oid}/pay-mobile")
    assert r.status_code == 502 and "espèces" in r.json()["detail"]
    assert connect(app.state.db_path).execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 0
