"""Accès SQLite et schéma (une base partagée, chaque donnée porte son restaurant_id)."""
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS restaurants (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    slug       TEXT NOT NULL UNIQUE,            -- adresse : /r/<slug>/...
    name       TEXT NOT NULL,
    active     INTEGER NOT NULL DEFAULT 1,      -- 0 = suspendu par la plateforme
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    -- Identité du restaurant : choisie par le patron, tout le reste de l'écran du client s'en déduit.
    logo         BLOB,                          -- PNG nettoyé, 512 px au plus
    logo_version INTEGER NOT NULL DEFAULT 0,    -- change à chaque envoi : sert à rafraîchir le cache
    logo_color   TEXT,                          -- couleur dominante du logo, calculée à l'envoi
    brand_color  TEXT,                          -- couleur choisie ; vide = automatique (couleur du logo)
    service_mode TEXT NOT NULL DEFAULT 'table' CHECK (service_mode IN ('table','comptoir')),
    -- Abonnement, suivi à la main par l'administrateur de la plateforme (rien n'est bloqué automatiquement).
    plan         TEXT NOT NULL DEFAULT 'standard',
    paid_until   TEXT,                          -- date (AAAA-MM-JJ) jusqu'à laquelle le restaurant est à jour
    on_trial     INTEGER NOT NULL DEFAULT 1     -- 1 tant que le restaurant n'a rien payé (période d'essai)
);
-- Comptes : admin (plateforme, sans restaurant) ou personnel d'un restaurant.
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER REFERENCES restaurants(id),
    name          TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('admin','caissier','cuisine','patron')),
    pw_salt       TEXT NOT NULL,
    pw_hash       TEXT NOT NULL,
    active        INTEGER NOT NULL DEFAULT 1,
    CHECK ((role = 'admin') = (restaurant_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS users_unique_name ON users(COALESCE(restaurant_id, 0), name);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
-- Une carte = un numéro + un jeton secret. Pas d'état : la boîte à l'entrée fait foi.
CREATE TABLE IF NOT EXISTS cards (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id),
    number        INTEGER NOT NULL,
    token         TEXT NOT NULL UNIQUE,
    UNIQUE (restaurant_id, number)
);
CREATE TABLE IF NOT EXISTS categories (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id),
    name          TEXT NOT NULL,
    position      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS menu_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id),
    name          TEXT NOT NULL,
    price         INTEGER NOT NULL,             -- en FCFA, entier
    available     INTEGER NOT NULL DEFAULT 1,
    category_id   INTEGER REFERENCES categories(id),
    description   TEXT NOT NULL DEFAULT '',
    photo         BLOB,                         -- JPEG nettoyé, 900 px au plus
    photo_version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS orders (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id  INTEGER NOT NULL REFERENCES restaurants(id),
    card_number    INTEGER NOT NULL,
    device_id      TEXT NOT NULL,               -- téléphone qui a commandé
    total          INTEGER NOT NULL,
    pay_choice     TEXT NOT NULL CHECK (pay_choice IN ('cash','mobile_money')),  -- choisi par le client
    cash_received_by INTEGER REFERENCES users(id),   -- caissier qui a pris les espèces
    cash_received_at TEXT,
    cash_code      TEXT,                        -- code à 4 caractères : le caissier le donne au client après paiement
    code_tries     INTEGER NOT NULL DEFAULT 0,  -- essais faux du client (5 max, puis nouveau code)
    -- en_attente_paiement -> payee -> en_preparation -> prete -> servie
    status         TEXT NOT NULL DEFAULT 'en_attente_paiement',
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    paid_at        TEXT,
    payment_method TEXT,                        -- mobile_money | cash | dev
    cash_by        INTEGER REFERENCES users(id) -- caissier qui a encaissé les espèces
);
-- Un code n'est unique que parmi les commandes encore en attente d'un même restaurant.
CREATE UNIQUE INDEX IF NOT EXISTS orders_pending_cash_code
    ON orders(restaurant_id, cash_code) WHERE status = 'en_attente_paiement' AND cash_code IS NOT NULL;
-- Paiement en ligne : la clé secrète du restaurant est CHIFFRÉE (la clé de chiffrement n'est pas en base).
CREATE TABLE IF NOT EXISTS payment_settings (
    restaurant_id INTEGER PRIMARY KEY REFERENCES restaurants(id),
    provider      TEXT NOT NULL,
    mode          TEXT NOT NULL CHECK (mode IN ('sandbox','live')),
    secret_enc    BLOB NOT NULL,
    key_hint      TEXT NOT NULL,                -- les 4 derniers caractères, pour reconnaître la clé sans la révéler
    enabled       INTEGER NOT NULL DEFAULT 0,
    updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
-- Une ligne par tentative de paiement en ligne. « paid_orphan » : argent reçu mais commande déjà réglée
-- autrement, ou montant différent : à rembourser ou à régler à la main (jamais ignoré).
CREATE TABLE IF NOT EXISTS payments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(id),
    order_id      INTEGER NOT NULL REFERENCES orders(id),
    provider      TEXT NOT NULL,
    reference     TEXT NOT NULL,
    pay_url       TEXT,
    amount        INTEGER NOT NULL,
    currency      TEXT NOT NULL DEFAULT 'XOF',
    status        TEXT NOT NULL DEFAULT 'created' CHECK (status IN ('created','paid','failed','paid_orphan')),
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    checked_at    TEXT,
    paid_at       TEXT,
    UNIQUE (provider, reference)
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


class Db:
    """Une connexion SQLite par thread : FastAPI exécute les routes dans un pool de threads,
    et partager une seule connexion entre eux plante dès que deux requêtes se croisent."""

    def __init__(self, path: str):
        self.path = path
        self._local = threading.local()

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=10)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 10000")  # attend au lieu d'échouer si la base est occupée
            conn.execute("PRAGMA foreign_keys = ON")
            self._local.conn = conn
        return conn

    def __getattr__(self, name):
        return getattr(self._conn(), name)


def connect(path: str) -> Db:
    return Db(path)


# --- Migrations ---------------------------------------------------------------------------------
# La version 1 est le schéma ci-dessus. Tout changement ULTÉRIEUR s'écrit ici comme une migration numérotée,
# jamais en modifiant l'historique : la base d'un restaurant en production doit pouvoir être mise à niveau
# sans perdre une seule ligne. Exemple d'une future migration :
#     (2, "ALTER TABLE restaurants ADD COLUMN phone TEXT;"),
# Chaque migration s'applique une seule fois, dans une transaction (tout ou rien), après une sauvegarde automatique.
MIGRATIONS: list[tuple[int, str]] = [
    # 2 : mots de passe provisoires. Un compte créé ou réinitialisé par quelqu'un d'autre reçoit un mot de passe
    # provisoire qu'il DOIT changer à la première connexion : ainsi personne ne connaît le mot de passe d'un autre.
    (2, """
        ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE users ADD COLUMN temp_expires_at TEXT;       -- limite de validité du mot de passe provisoire
        ALTER TABLE users ADD COLUMN last_login_at TEXT;         -- vide = jamais connecté depuis le dernier provisoire
        ALTER TABLE users ADD COLUMN password_changed_at TEXT;
    """),
    # 3 : suppression d'un compte. La ligne est gardée (l'historique des encaissements doit rester lisible),
    # mais le compte est inutilisable pour toujours et disparaît des listes.
    (3, "ALTER TABLE users ADD COLUMN deleted_at TEXT;"),
    # 4 : index. Cuisine, caisse, tableau de bord et historique filtrent tous par restaurant + statut/date ;
    # sans index, chaque écran relit toute la table des commandes, et ça ralentit à mesure que l'historique grossit.
    (4, """
        CREATE INDEX IF NOT EXISTS orders_by_restaurant_status ON orders(restaurant_id, status, created_at);
        CREATE INDEX IF NOT EXISTS orders_by_device ON orders(device_id, created_at);
        CREATE INDEX IF NOT EXISTS order_items_by_order ON order_items(order_id);
        CREATE INDEX IF NOT EXISTS payments_by_order ON payments(order_id);
        CREATE INDEX IF NOT EXISTS payments_by_restaurant_status ON payments(restaurant_id, status);
        CREATE INDEX IF NOT EXISTS sessions_by_user ON sessions(user_id);
    """),
]


class MigrationError(RuntimeError):
    pass


def safety_copy(conn, label: str) -> str | None:
    """Copie de sécurité autonome (un seul fichier) à côté de la base, avant une opération irréversible.
    Renvoie le nom du fichier, ou None pour une base vide ou en mémoire."""
    import os
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    if not path or path == ":memory:" or not os.path.exists(path) or os.path.getsize(path) == 0:
        return None
    return _backup_before_migration(conn, path, label)


def _backup_before_migration(conn, path: str, version) -> str | None:
    """Copie de sécurité à côté de la base, avant de la modifier. Rien à faire pour une base vide."""
    import os
    import time as _time
    if not path or path == ":memory:" or not os.path.exists(path) or os.path.getsize(path) == 0:
        return None
    target = f"{path}.avant-{version}-{_time.strftime('%Y%m%d-%H%M%S')}"
    import sqlite3 as _sqlite3
    dest = _sqlite3.connect(target)
    try:
        conn._conn().backup(dest)
        dest.execute("PRAGMA journal_mode = DELETE")   # un seul fichier autonome, sans fichiers annexes -wal / -shm
    finally:
        dest.close()
    os.chmod(target, 0o600)
    return target


def init_db(conn) -> None:
    """Crée la base si elle est neuve, ou la met à niveau. Refuse de démarrer sur une base qu'elle ne comprend pas."""
    conn.execute("PRAGMA journal_mode = WAL")  # lectures et écriture en parallèle (réglage durable de la base)
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                 "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT (datetime('now')))")
    conn.commit()
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    latest = max([1] + [v for v, _ in MIGRATIONS])
    if applied and max(applied) > latest:
        raise MigrationError(f"Cette base est plus récente (version {max(applied)}) que l'application (version {latest}). "
                             "Mettez l'application à jour : ne la faites jamais tourner sur une base plus récente.")
    brand_new = 1 not in applied
    if brand_new:
        existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")} - {"schema_migrations"}
        if existing and not {"restaurants", "orders", "payments", "payment_settings"} <= existing:
            raise MigrationError("Cette base vient d'une ancienne version de développement et ne peut pas être mise à niveau. "
                                 "Repartez d'une base neuve.")
        conn.executescript(SCHEMA)
        conn.execute("INSERT INTO schema_migrations(version) VALUES (1)")
        conn.commit()
        applied.add(1)
    pending = [(v, sql) for v, sql in sorted(MIGRATIONS) if v not in applied]
    if pending and not brand_new:   # une base qui vient d'être créée est vide : rien à protéger
        path = conn.execute("PRAGMA database_list").fetchone()[2]
        _backup_before_migration(conn, path, f"migration-{pending[0][0]}")
    for version, sql in pending:
        try:
            conn.executescript(f"BEGIN;\n{sql}\nINSERT INTO schema_migrations(version) VALUES ({int(version)});\nCOMMIT;")
        except Exception as e:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise MigrationError(f"Migration {version} échouée, base inchangée : {e}") from e
    conn.commit()


def schema_version(conn) -> int:
    return conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]
