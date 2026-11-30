"""WinnerQRCode : commande par QR code, paiement obligatoire avant cuisine."""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3

from pathlib import Path

from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .db import connect, init_db

STATIC = Path(__file__).parent / "static"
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

    def current_card(token: str | None) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM cards WHERE token = ?", (token or "",)).fetchone()
        if not row:
            raise HTTPException(401, "Scannez le QR code de votre carte")
        return row

    # --- Client -------------------------------------------------------------
    @app.get("/c/{token}")
    def scan(token: str, response: Response, sid: str | None = Cookie(default=None)):
        """Scan du QR : retient la carte et identifie ce téléphone. Aucun verrou."""
        card = conn.execute("SELECT * FROM cards WHERE token = ?", (token,)).fetchone()
        if not card:
            raise HTTPException(404, "QR code inconnu")
        response.set_cookie("sid", sid or secrets.token_urlsafe(24), httponly=True, samesite="lax")
        response.set_cookie("card", token, httponly=True, samesite="lax")
        return {"card": card["number"]}

    @app.get("/api/menu")
    def menu():
        rows = conn.execute("SELECT id, name, price FROM menu_items WHERE available=1").fetchall()
        return [dict(r) for r in rows]

    @app.post("/api/orders")
    def create_order(body: OrderIn, sid: str | None = Cookie(default=None),
                     card: str | None = Cookie(default=None)):
        """Crée la commande en attente de paiement. La cuisine ne la voit PAS."""
        if not sid:
            raise HTTPException(401, "Scannez le QR code de votre carte")
        row = current_card(card)
        items, total = [], 0
        for line in body.lines:
            it = conn.execute(
                "SELECT * FROM menu_items WHERE id=? AND available=1", (line.item_id,)).fetchone()
            if not it:
                raise HTTPException(400, f"Article {line.item_id} indisponible")
            total += it["price"] * line.qty  # prix calculé côté serveur, jamais côté client
            items.append((it, line.qty))
        cur = conn.execute(
            "INSERT INTO orders(card_number, device_id, total) VALUES (?, ?, ?)",
            (row["number"], sid, total))
        oid = cur.lastrowid
        conn.executemany(
            "INSERT INTO order_items(order_id,item_id,name,price,qty) VALUES (?,?,?,?,?)",
            [(oid, it["id"], it["name"], it["price"], q) for it, q in items])
        conn.commit()
        return {"order_id": oid, "total": total, "status": "en_attente_paiement"}

    @app.get("/api/orders/{order_id}")
    def order_status(order_id: int, sid: str | None = Cookie(default=None)):
        row = conn.execute(
            "SELECT id, total, status FROM orders WHERE id=? AND device_id=?",
            (order_id, sid or "")).fetchone()
        if not row:
            raise HTTPException(404, "Commande introuvable")
        return dict(row)

    # --- Paiement -----------------------------------------------------------
    def mark_paid(order_id: int, method: str) -> bool:
        cur = conn.execute(
            "UPDATE orders SET status='payee', paid_at=datetime('now'), payment_method=? "
            "WHERE id=? AND status='en_attente_paiement'", (method, order_id))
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
        if data.get("status") == "success" and mark_paid(int(data["order_id"]), "mobile_money"):
            return {"ok": True}
        return {"ok": False}

    if dev_mode:
        @app.post("/api/dev/pay/{order_id}")
        def simulate_pay(order_id: int):
            """Simule un paiement réussi (désactivé hors ENV=dev)."""
            return {"ok": mark_paid(order_id, "dev")}

    # --- Caisse (paiement en espèces) ---------------------------------------
    @app.get("/api/cashier/pending", dependencies=[Depends(staff)])
    def pending_orders():
        """Commandes pas encore payées : le caissier retrouve celle du client."""
        rows = conn.execute(
            "SELECT id, card_number, total, created_at FROM orders "
            "WHERE status='en_attente_paiement' ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    @app.post("/api/cashier/{order_id}/cash", dependencies=[Depends(staff)])
    def pay_cash(order_id: int):
        """Le caissier a encaissé les espèces : la commande part en cuisine."""
        if not mark_paid(order_id, "cash"):
            raise HTTPException(400, "Commande introuvable ou déjà payée")
        return {"order_id": order_id, "status": "payee"}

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

    # --- Tableau de bord du patron -----------------------------------------
    @app.get("/api/dashboard", dependencies=[Depends(staff)])
    def dashboard():
        """Chiffres du jour (UTC) : uniquement les commandes payées."""
        paid = "status != 'en_attente_paiement' AND date(paid_at) = date('now')"
        tot = conn.execute(
            f"SELECT COALESCE(SUM(total),0) AS revenue, COUNT(*) AS orders FROM orders WHERE {paid}"
        ).fetchone()
        methods = conn.execute(
            f"SELECT payment_method, SUM(total) AS t FROM orders WHERE {paid} GROUP BY payment_method"
        ).fetchall()
        top = conn.execute(
            "SELECT i.name, SUM(i.qty) AS qty, SUM(i.qty * i.price) AS amount "
            "FROM order_items i JOIN orders o ON o.id = i.order_id "
            "WHERE o.status != 'en_attente_paiement' AND date(o.paid_at) = date('now') "
            "GROUP BY i.name ORDER BY qty DESC LIMIT 5").fetchall()
        pending = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE status='en_attente_paiement'").fetchone()[0]
        return {"revenue": tot["revenue"], "orders": tot["orders"], "pending": pending,
                "by_method": {m["payment_method"]: m["t"] for m in methods},
                "top_items": [dict(r) for r in top]}

    # --- Pages web du personnel --------------------------------------------
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    for name in ("cuisine", "caisse", "patron"):
        app.add_api_route(f"/{name}", (lambda n=name: FileResponse(STATIC / f"{n}.html")),
                          methods=["GET"], include_in_schema=False)

    return app


app = create_app() if os.getenv("WINNERQR_AUTOSTART", "1") == "1" else None
