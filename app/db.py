"""Accès SQLite et schéma."""
import sqlite3

SCHEMA = """
-- Une carte = un numéro + un jeton secret. Pas d'état : la boîte à l'entrée fait foi
-- (carte dans la boîte = libre, carte sur une table = occupée).
CREATE TABLE IF NOT EXISTS cards (
    number INTEGER PRIMARY KEY,
    token  TEXT NOT NULL UNIQUE
);
-- Comptes du personnel : un compte par personne, avec un rôle.
CREATE TABLE IF NOT EXISTS users (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT NOT NULL UNIQUE,
    role    TEXT NOT NULL CHECK (role IN ('caissier','cuisine','patron')),
    pw_salt TEXT NOT NULL,
    pw_hash TEXT NOT NULL,
    active  INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS menu_items (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    name      TEXT NOT NULL,
    price     INTEGER NOT NULL,                -- en FCFA, entier
    available INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS orders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    card_number INTEGER NOT NULL REFERENCES cards(number),
    device_id   TEXT NOT NULL,        -- téléphone qui a commandé
    total       INTEGER NOT NULL,
    -- en_attente_paiement -> payee -> en_preparation -> prete -> servie
    status      TEXT NOT NULL DEFAULT 'en_attente_paiement',
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    paid_at     TEXT,
    payment_method TEXT,              -- mobile_money | cash | dev
    cash_by     INTEGER REFERENCES users(id)  -- caissier qui a encaissé les espèces
);
CREATE TABLE IF NOT EXISTS order_items (
    order_id INTEGER NOT NULL REFERENCES orders(id),
    item_id  INTEGER NOT NULL REFERENCES menu_items(id),
    name     TEXT NOT NULL,
    price    INTEGER NOT NULL,
    qty      INTEGER NOT NULL
);
"""

DEMO_MENU = [("Poulet braisé", 3500), ("Poisson braisé", 4000),
             ("Alloco", 1500), ("Jus de bissap", 500)]


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection, seed_menu: bool = True) -> None:
    conn.executescript(SCHEMA)
    if seed_menu and conn.execute("SELECT COUNT(*) FROM menu_items").fetchone()[0] == 0:
        conn.executemany("INSERT INTO menu_items(name, price) VALUES (?, ?)", DEMO_MENU)
    conn.commit()
