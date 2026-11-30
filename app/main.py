"""WinnerQRCode : commande par QR code, paiement obligatoire avant cuisine."""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3

from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .db import connect, init_db

KITCHEN_FLOW = {"payee": "en_preparation", "en_preparation": "prete", "prete": "servie"}


class OrderLine(BaseModel):
    item_id: int
    qty: int = Field(ge=1, le=20)


class OrderIn(BaseModel):
    lines: list[OrderLine] = Field(min_length=1, max_length=30)


def create_app(db_path: str | None = None) -> FastAPI:
    db_path = db_path or os.getenv("DB_PATH", "winnerqr.db")
    staff_key = os.getenv("STAFF_KEY", "dev-staff-key")
    pay_secret = os.getenv("PAYMENT_SECRET", "dev-payment-secret")
    dev_mode = os.getenv("ENV", "dev") == "dev"

    conn = connect(db_path)
    init_db(conn)
    app = FastAPI(title="WinnerQRCode")

    def staff(x_staff_key: str = Header(default="")):
        if not hmac.compare_digest(x_staff_key, staff_key):
            raise HTTPException(401, "Clé du personnel invalide")

    def session_card(sid: str | None) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM cards WHERE device_id = ? AND status = 'en_session'", (sid or "",)
        ).fetchone()
        if not row:
            raise HTTPException(401, "Scannez le QR code de votre carte")
        return row

    # --- Client -------------------------------------------------------------
    @app.get("/c/{token}")
    def scan(token: str, response: Response, sid: str | None = Cookie(default=None)):
        """Scan du QR : ouvre la session et la verrouille sur ce téléphone."""
        card = conn.execute("SELECT * FROM cards WHERE token = ?", (token,)).fetchone()
        if not card:
            raise HTTPException(404, "QR code inconnu")
        if card["status"] == "en_session" and card["device_id"] != sid:
            raise HTTPException(409, "Cette carte est déjà utilisée")
        if card["status"] == "libre":
            sid = secrets.token_urlsafe(24)
            conn.execute(
                "UPDATE cards SET status='en_session', device_id=?, opened_at=datetime('now') "
                "WHERE number=?", (sid, card["number"]))
            conn.commit()
        response.set_cookie("sid", sid, httponly=True, samesite="lax")
        return {"card": card["number"], "message": "Session ouverte"}

    @app.get("/api/menu")
    def menu():
        rows = conn.execute("SELECT id, name, price FROM menu_items WHERE available=1").fetchall()
        return [dict(r) for r in rows]

    @app.post("/api/orders")
    def create_order(body: OrderIn, sid: str | None = Cookie(default=None)):
        """Crée la commande en attente de paiement. La cuisine ne la voit PAS."""
        card = session_card(sid)
        items, total = [], 0
        for line in body.lines:
            it = conn.execute(
                "SELECT * FROM menu_items WHERE id=? AND available=1", (line.item_id,)).fetchone()
            if not it:
                raise HTTPException(400, f"Article {line.item_id} indisponible")
            total += it["price"] * line.qty  # prix calculé côté serveur, jamais côté client
            items.append((it, line.qty))
        cur = conn.execute(
            "INSERT INTO orders(card_number, total) VALUES (?, ?)", (card["number"], total))
        oid = cur.lastrowid
        conn.executemany(
            "INSERT INTO order_items(order_id,item_id,name,price,qty) VALUES (?,?,?,?,?)",
            [(oid, it["id"], it["name"], it["price"], q) for it, q in items])
        conn.commit()
        return {"order_id": oid, "total": total, "status": "en_attente_paiement"}

    @app.get("/api/orders/{order_id}")
    def order_status(order_id: int, sid: str | None = Cookie(default=None)):
        card = session_card(sid)
        row = conn.execute(
            "SELECT id, total, status FROM orders WHERE id=? AND card_number=?",
            (order_id, card["number"])).fetchone()
        if not row:
            raise HTTPException(404, "Commande introuvable")
        return dict(row)

    # --- Paiement -----------------------------------------------------------
    def mark_paid(order_id: int) -> bool:
        cur = conn.execute(
            "UPDATE orders SET status='payee', paid_at=datetime('now') "
            "WHERE id=? AND status='en_attente_paiement'", (order_id,))
        conn.commit()
        return cur.rowcount == 1

    @app.post("/api/payments/webhook")
    async def payment_webhook(request: Request, x_signature: str = Header(default="")):
        """Appelé par l'opérateur de paiement. Signature HMAC obligatoire."""
        raw = await request.body()
        expected = hmac.new(pay_secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(x_signature, expected):
            raise HTTPException(401, "Signature invalide")
        data = json.loads(raw)
        if data.get("status") == "success" and mark_paid(int(data["order_id"])):
            return {"ok": True}
        return {"ok": False}

    if dev_mode:
        @app.post("/api/dev/pay/{order_id}")
        def simulate_pay(order_id: int):
            """Simule un paiement réussi (désactivé hors ENV=dev)."""
            return {"ok": mark_paid(order_id)}

    # --- Cuisine / personnel -----------------------------------------------
    @app.get("/api/kitchen", dependencies=[Depends(staff)])
    def kitchen():
        """Uniquement les commandes PAYÉES et pas encore servies."""
        orders = conn.execute(
            "SELECT id, card_number, status, paid_at FROM orders "
            "WHERE status IN ('payee','en_preparation','prete') ORDER BY paid_at").fetchall()
        out = []
        for o in orders:
            lines = conn.execute(
                "SELECT name, qty FROM order_items WHERE order_id=?", (o["id"],)).fetchall()
            out.append({**dict(o), "lines": [dict(line) for line in lines]})
        return out

    @app.post("/api/kitchen/{order_id}/next", dependencies=[Depends(staff)])
    def advance(order_id: int):
        o = conn.execute("SELECT status FROM orders WHERE id=?", (order_id,)).fetchone()
        if not o or o["status"] not in KITCHEN_FLOW:
            raise HTTPException(400, "Commande inexistante ou non payée")
        new = KITCHEN_FLOW[o["status"]]
        conn.execute("UPDATE orders SET status=? WHERE id=?", (new, order_id))
        conn.commit()
        return {"order_id": order_id, "status": new}

    @app.post("/api/cards/{number}/release", dependencies=[Depends(staff)])
    def release_card(number: int):
        """Le client part, la carte est rendue : le numéro redevient libre."""
        cur = conn.execute(
            "UPDATE cards SET status='libre', device_id=NULL, opened_at=NULL WHERE number=?",
            (number,))
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(404, "Carte inconnue")
        return {"card": number, "status": "libre"}

    @app.get("/api/cards", dependencies=[Depends(staff)])
    def cards():
        rows = conn.execute("SELECT number, status, opened_at FROM cards ORDER BY number")
        return [dict(r) for r in rows]

    return app


app = create_app() if os.getenv("WINNERQR_AUTOSTART", "1") == "1" else None
