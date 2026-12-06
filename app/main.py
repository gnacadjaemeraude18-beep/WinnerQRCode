"""WinnerQRCode (SaaS multi-restaurants) : commande par QR code, paiement avant cuisine.

Isolation : chaque requête du personnel est filtrée par le restaurant de la session ;
chaque requête client par le restaurant de la carte scannée. Jamais par un identifiant
envoyé par le navigateur.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import time
from typing import Annotated, Literal
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Cookie, Depends, FastAPI, HTTPException, Header, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from .images import BadImage, clean_logo, clean_photo, qr_png
from .payments import CURRENCY, FedaPay, KeyRefused, PaymentError
from .secrets_box import SecretsBox, generate_key
from .theme import DEFAULT_COLOR, make_theme, normalize_color
from .auth import check_password, hash_password, new_token, temp_password, token_hash, verify_password
from . import __version__
from .db import DEMO_MENU, connect, init_db, safety_copy, schema_version

STATIC = Path(__file__).parent / "static"
# Pas de 0/O, 1/I/L : le caissier recopie ce que le client lui montre.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
MAX_CODE_TRIES = 5
MAX_PENDING_PER_PHONE = 3     # commandes non payées en même temps, par téléphone
PRUNE_AT = 2000              # au-delà de ce nombre de compteurs en mémoire, on oublie les anciens
MAX_PENDING_PER_CARD = 20     # commandes non payées créées dans la dernière heure, par carte (quel que soit le téléphone)
CARD_WINDOW_MINUTES = 60      # au-delà, une commande en attente ne compte plus dans le plafond de la carte
MAX_ORDERS_PER_IP = 30        # commandes créées en 10 minutes depuis une même adresse, tous téléphones confondus
                              # (large : le wifi d'un restaurant partage une seule adresse)
MAX_PAY_FAILURES = 5          # échecs de création d'un paiement en 10 minutes, par commande
RESERVATION_SECONDS = 120     # une réservation de paiement plus ancienne est jugée abandonnée
MAX_PENDING_PER_RESTAURANT = 500   # idem pour tout un restaurant
MAX_ORDERS_PER_10_MIN = 10    # frein contre les envois en rafale
VISIT_HOURS = 12              # « mes commandes » : la visite en cours
KITCHEN_FLOW = {"payee": "en_preparation", "en_preparation": "prete", "prete": "servie"}
STAFF_ROLES = ("caissier", "cuisine", "patron")
security_log = logging.getLogger("winnerqr.security")
if not security_log.handlers:   # événements de sécurité et de paiement, sur la sortie standard (lue par l'hébergeur)
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s : %(message)s"))
    security_log.addHandler(_h)
    security_log.setLevel(logging.INFO)
PAGES = ("cuisine", "caisse", "patron", "comptes", "menu", "cartes", "historique", "restaurant", "paiement")
SLUG_RE = r"^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$"


# Un identifiant venu du navigateur ne peut pas dépasser ce que la base sait stocker : au-delà, réponse 422 claire.
DbId = Annotated[int, Field(le=2**31)]


class OrderLine(BaseModel):
    item_id: DbId
    qty: int = Field(ge=1, le=20)


class OrderIn(BaseModel):
    lines: list[OrderLine] = Field(min_length=1, max_length=30)
    payment: Literal["cash", "mobile_money"]  # choisi par le client : décide qui voit la commande


class PaySettingsIn(BaseModel):
    provider: str
    mode: Literal["sandbox", "live"]
    secret_key: str | None = Field(default=None, min_length=16, max_length=200, pattern=r"^\S+$")  # jamais renvoyée ensuite
    enabled: bool = False


class CodeIn(BaseModel):
    code: str = Field(min_length=3, max_length=12)


class PaymentChoiceIn(BaseModel):
    payment: Literal["cash", "mobile_money"]


class LoginIn(BaseModel):
    restaurant: str | None = Field(default=None, max_length=40)  # absent = compte de la plateforme
    name: str = Field(max_length=80)
    password: str = Field(max_length=200)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=100)
    new_password: str = Field(min_length=8, max_length=100)


class UserIn(BaseModel):
    """Création d'un compte : on ne choisit PAS son mot de passe, le système en génère un provisoire."""
    name: str = Field(min_length=2, max_length=40)
    role: str


def _check_price(v):
    """Un plat gratuit enverrait un montant nul au service de paiement : on le refuse avec un message clair."""
    if isinstance(v, int) and not isinstance(v, bool) and v < 1:
        raise ValueError("Le prix doit être d'au moins 1 FCFA. Indiquez le prix du plat.")
    return v


class ItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    price: int = Field(ge=1, le=1_000_000)
    _price_msg = field_validator("price", mode="before")(_check_price)
    description: str = Field(default="", max_length=200)
    category_id: DbId | None = None


class ItemPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    price: int | None = Field(default=None, ge=1, le=1_000_000)
    _price_msg = field_validator("price", mode="before")(_check_price)
    available: bool | None = None
    description: str | None = Field(default=None, max_length=200)
    category_id: DbId | None = None   # null explicite = « sans catégorie »


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)


class CategoryOrderIn(BaseModel):
    ids: list[DbId] = Field(max_length=60)


class RestaurantPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    brand_color: str | None = None   # null explicite = couleur automatique (celle du logo)
    service_mode: Literal["table", "comptoir"] | None = None


class CardsIn(BaseModel):
    count: int = Field(ge=1, le=200)


class SubscriptionIn(BaseModel):
    paid_until: str | None = None                       # date précise (AAAA-MM-JJ)
    extend_days: int | None = Field(default=None, ge=1, le=400)   # ou : prolonger de N jours


class AdminIn(BaseModel):
    name: str = Field(min_length=2, max_length=40)


class DeleteRestaurantIn(BaseModel):
    confirm: str = Field(max_length=60)   # l'adresse exacte du restaurant, tapée à la main


class RestaurantIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    slug: str = Field(pattern=SLUG_RE)
    patron_name: str = Field(min_length=2, max_length=40)
    cards: int = Field(default=20, ge=0, le=200)
    demo_menu: bool = False


def create_app(db_path: str | None = None) -> FastAPI:
    db_path = db_path or os.getenv("DB_PATH", "winnerqr.db")
    pay_secret = os.getenv("PAYMENT_SECRET", "dev-payment-secret")
    dev_mode = os.getenv("ENV", "dev") == "dev"
    # « Le jour » se compte en heure locale (Bénin = UTC+1). Les dates sont stockées en UTC.
    temp_days = int(os.getenv("TEMP_PASSWORD_DAYS", "7"))   # validité d'un mot de passe provisoire jamais utilisé
    trial_days = int(os.getenv("TRIAL_DAYS", "30"))   # essai offert à la création d'un restaurant
    stale_hours = int(os.getenv("STALE_HOURS", "6"))  # une commande jamais payée disparaît après ce délai
    # Mobile Money réel pas encore branché : proposé au client seulement en test, ou si on l'active explicitement.
    mobile_master = os.getenv("MOBILE_MONEY_ENABLED", "1" if dev_mode else "0") == "1"   # interrupteur général
    tz = int(os.getenv("TZ_OFFSET_HOURS", "1"))
    local_day = f"date(paid_at, '{tz:+d} hours')"
    local_day_o = f"date(o.paid_at, '{tz:+d} hours')"
    today = f"date('now', '{tz:+d} hours')"

    base_url = os.getenv("BASE_URL", "")
    if dev_mode and urlparse(base_url).scheme == "https":
        # Le paiement simulé (/api/dev/pay) est ouvert en ENV=dev : une adresse publique en https signale un vrai
        # serveur resté en mode développement. On refuse de démarrer plutôt que d'offrir des commandes gratuites.
        raise RuntimeError("ENV vaut « dev » mais BASE_URL est une adresse https : le paiement simulé serait ouvert à tous. "
                           "Mettez ENV=prod, ou retirez BASE_URL.")
    if not dev_mode:
        # En production on refuse de démarrer avec des réglages dangereux, plutôt que de tourner « presque » sécurisé.
        problems = []
        if urlparse(base_url).scheme != "https" or not urlparse(base_url).netloc:
            problems.append("BASE_URL doit être l'adresse publique en https (ex. https://commande.mon-domaine.com)")
        if not os.getenv("SECRETS_KEY"):
            problems.append("SECRETS_KEY est obligatoire : elle chiffre les clés de paiement (python -m tools.make_secrets_key)")
        if problems:
            raise RuntimeError("Réglages de production invalides : " + " ; ".join(problems))
    try:
        box = SecretsBox(os.getenv("SECRETS_KEY") or generate_key())   # en développement : clé temporaire, perdue à l'arrêt
    except ValueError as e:
        raise RuntimeError(str(e))

    conn = connect(db_path)
    init_db(conn)
    app = FastAPI(title="WinnerQRCode", docs_url="/docs" if dev_mode else None,
                  redoc_url="/redoc" if dev_mode else None, openapi_url="/openapi.json" if dev_mode else None)
    app.state.db_path = db_path
    app.state.dev_mode = dev_mode
    # Services de paiement disponibles : nom -> fabrique(mode). Les tests y ajoutent un faux service.
    app.state.providers = {"fedapay": lambda mode: FedaPay(mode)}

    # --- Protections communes à toutes les réponses ---------------------------------------------
    CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
           "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
           "frame-ancestors 'none'")
    UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
    BODY_LIMIT, UPLOAD_LIMIT = 100_000, 6_000_000   # JSON : 100 Ko ; images : 6 Mo

    def refuse(status: int, detail: str) -> JSONResponse:
        return JSONResponse({"detail": detail}, status_code=status)

    @app.middleware("http")
    async def protections(request: Request, call_next):
        path = request.url.path
        if request.method in UNSAFE:
            # 1. Une requête qui MODIFIE quelque chose ne doit venir que de nos propres pages (contre le CSRF).
            origin, site = request.headers.get("origin"), request.headers.get("sec-fetch-site")
            if not path.startswith("/api/payments/webhook"):
                host = request.headers.get("host", "")
                allowed = {host, urlparse(base_url).netloc} - {""}
                if (origin is not None and urlparse(origin).netloc not in allowed) or site == "cross-site":
                    security_log.warning("requête d'une autre origine refusée : %s %s origine=%s", request.method, path, origin)
                    return refuse(403, "Origine non autorisée")
            # 2. Taille bornée, et pas de corps « en morceaux » sans taille annoncée.
            length = request.headers.get("content-length")
            if length is None and "chunked" in request.headers.get("transfer-encoding", "").lower():
                return refuse(411, "Taille de la requête requise")
            limit = UPLOAD_LIMIT if path.endswith(("/logo", "/photo")) else BODY_LIMIT
            if length and length.isdigit() and int(length) > limit:
                return refuse(413, "Requête trop volumineuse")
        response = await call_next(request)
        h = response.headers
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "no-referrer"
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
        h["Content-Security-Policy"] = CSP
        h["Cross-Origin-Opener-Policy"] = "same-origin"
        if not dev_mode:
            h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if path.startswith("/api/") and "cache-control" not in h:
            h["Cache-Control"] = "no-store"   # jamais de données privées dans un cache
        return response

    @app.exception_handler(OverflowError)
    async def id_out_of_range(request: Request, exc: OverflowError):
        # Réservé aux identifiants placés dans l'URL (ex. /api/orders/99999999999999999999) : un nombre plus grand que
        # ce que SQLite sait stocker ne peut correspondre à rien. Les nombres du corps de requête sont bornés par
        # DbId (réponse 422) : ils n'arrivent donc jamais ici.
        return JSONResponse({"detail": "Introuvable"}, status_code=404)

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        security_log.exception("erreur interne sur %s %s", request.method, request.url.path)
        return JSONResponse({"detail": "Erreur interne. Réessayez, ou contactez le support."}, status_code=500)

    def pay_settings(rid: int):
        return conn.execute("SELECT * FROM payment_settings WHERE restaurant_id = ?", (rid,)).fetchone()

    def key_readable(settings) -> bool:
        """La clé enregistrée est-elle encore lisible avec la clé de chiffrement actuelle (SECRETS_KEY) ?
        Non si SECRETS_KEY a changé depuis l'enregistrement : le patron doit alors ressaisir sa clé."""
        try:
            box.decrypt(settings["secret_enc"])
            return True
        except ValueError:
            return False

    def online_ready(rid: int) -> bool:
        s_ = pay_settings(rid)
        return bool(s_ and s_["enabled"] and key_readable(s_))   # une clé illisible n'est pas proposée aux clients

    def mobile_ok(rid: int) -> bool:
        """Le client peut-il choisir Mobile Money ? Oui si l'interrupteur général est ouvert ET que le restaurant a
        un paiement en ligne activé, ou, en développement seulement, le paiement simulé."""
        return mobile_master and (online_ready(rid) or dev_mode)

    def provider_and_secret(settings):
        factory = app.state.providers.get(settings["provider"])
        if factory is None:
            raise PaymentError("Service de paiement inconnu")
        try:
            return factory(settings["mode"]), box.decrypt(settings["secret_enc"])
        except ValueError as e:
            raise PaymentError(str(e))

    def identity(rid: int) -> dict:
        """Nom, logo, couleur et thème d'un restaurant. La couleur est celle choisie par le patron ;
        sinon celle du logo ; sinon la couleur par défaut. Tout le reste en est déduit."""
        r = conn.execute("SELECT slug, name, logo IS NOT NULL AS has_logo, logo_version, logo_color, brand_color, "
                         "service_mode FROM restaurants WHERE id = ?", (rid,)).fetchone()
        color = r["brand_color"] or r["logo_color"] or DEFAULT_COLOR
        return {"slug": r["slug"], "name": r["name"], "service_mode": r["service_mode"],
                "logo": f"/media/logo/{r['slug']}?v={r['logo_version']}" if r["has_logo"] else None,
                "color": color, "color_is_auto": r["brand_color"] is None, "logo_color": r["logo_color"],
                "theme": make_theme(color)}

    def today_local() -> date:
        return (datetime.now(timezone.utc) + timedelta(hours=tz)).date()

    def subscription(row) -> dict:
        """État d'abonnement : essai, à jour, bientôt expiré (7 jours) ou expiré. Informatif : rien n'est bloqué."""
        until = row["paid_until"]
        if not until:
            return {"status": "aucun", "paid_until": None, "days_left": None, "on_trial": bool(row["on_trial"]), "plan": row["plan"]}
        left = (date.fromisoformat(until) - today_local()).days
        status = "expire" if left < 0 else "bientot" if left <= 7 else "essai" if row["on_trial"] else "actif"
        return {"status": status, "paid_until": until, "days_left": left, "on_trial": bool(row["on_trial"]), "plan": row["plan"]}

    @contextmanager
    def tx():
        """Valide l'écriture, ou l'annule si elle échoue. Sans cela, une écriture refusée
        (doublon, par exemple) laisse sa transaction ouverte et bloque les autres requêtes."""
        try:
            yield
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    # --- Authentification du personnel -------------------------------------
    IP_WINDOW, IP_MAX_FAILURES = 600, 30            # 30 échecs en 10 minutes, tous comptes confondus
    ACCOUNT_MAX_FAILURES = 20                       # 20 échecs en 10 minutes sur un compte, toutes adresses confondues
    ADDRESS_MAX_FAILURES, ADDRESS_BLOCK_SECONDS = 5, 300   # 5 échecs sur un compte depuis une même adresse : 5 minutes
    # (restaurant, nom, adresse) -> (échecs, bloqué jusqu'à, heure du dernier échec)
    failures: dict[tuple, tuple[int, float, float]] = {}
    account_failures: dict[tuple, list[float]] = {}  # (restaurant, nom) -> heures des échecs récents, toutes adresses
    ip_failures: dict[str, list[float]] = {}        # adresse IP -> heures des échecs récents
    wh_hits: dict[str, list[float]] = {}            # restaurant -> heures des notifications reçues
    order_hits: dict[str, list[float]] = {}         # adresse IP -> heures des commandes créées
    pay_failures: dict[int, list[float]] = {}       # commande -> heures des échecs de création de paiement
    app.state.counters = {"failures": failures, "account_failures": account_failures, "ip_failures": ip_failures,
                          "wh_hits": wh_hits, "order_hits": order_hits, "pay_failures": pay_failures}   # lus par les tests

    def prune_attempts() -> None:
        """Ces compteurs vivent en mémoire : sans nettoyage, un attaquant qui invente des noms ou des adresses
        les ferait grossir sans fin. Au-delà d'un seuil, on oublie ce qui est ancien (selon la DERNIÈRE activité :
        un compteur encore actif n'est jamais effacé)."""
        if len(failures) + len(account_failures) + len(ip_failures) + len(wh_hits) + len(order_hits) + len(pay_failures) < PRUNE_AT:
            return
        now = time.time()
        for k in [k for k, (_, until, last) in failures.items() if until < now and last < now - IP_WINDOW]:
            failures.pop(k, None)
        for table, window in ((account_failures, IP_WINDOW), (ip_failures, IP_WINDOW), (wh_hits, 60),
                              (order_hits, 600), (pay_failures, 600)):
            for k in [k for k, v in table.items() if not any(t > now - window for t in v)]:
                table.pop(k, None)
    SESSION_HOURS = 12

    def user_from_cookie(staff_session: str | None = Cookie(default=None)) -> sqlite3.Row:
        row = conn.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
            "LEFT JOIN restaurants r ON r.id = u.restaurant_id "
            "WHERE s.token_hash = ? AND u.active = 1 AND (u.restaurant_id IS NULL OR r.active = 1) "
            f"AND s.created_at > datetime('now', '-{SESSION_HOURS} hours')",
            (token_hash(staff_session or ""),)).fetchone()
        if not row:
            raise HTTPException(401, "Connexion requise")
        return row

    PASSWORD_CHANGE_REQUIRED = "password_change_required"

    def settled(user: sqlite3.Row) -> sqlite3.Row:
        """Tant que le mot de passe provisoire n'a pas été remplacé, toutes les fonctions sont fermées."""
        if user["must_change_password"]:
            raise HTTPException(403, PASSWORD_CHANGE_REQUIRED)
        return user

    def require(*roles: str):
        """Personnel d'un restaurant. Le patron a accès à tout dans SON restaurant."""
        def dep(user: sqlite3.Row = Depends(user_from_cookie)) -> sqlite3.Row:
            settled(user)
            if user["role"] == "admin" or (user["role"] != "patron" and user["role"] not in roles):
                raise HTTPException(403, "Accès refusé pour votre rôle")
            return user
        return dep

    def require_admin(user: sqlite3.Row = Depends(user_from_cookie)) -> sqlite3.Row:
        settled(user)
        if user["role"] != "admin":
            raise HTTPException(403, "Réservé à la plateforme")
        return user

    def issue_temp_password(user_id: int, name: str, role: str) -> str:
        """Génère un mot de passe provisoire, ne le garde QUE haché, et oblige à le changer à la première connexion.
        À appeler dans une transaction. Le texte en clair n'est renvoyé qu'une fois, à celui qui crée ou réinitialise."""
        pw = temp_password(name, role)
        salt, digest = hash_password(pw)
        conn.execute("UPDATE users SET pw_salt = ?, pw_hash = ?, must_change_password = 1, last_login_at = NULL, "
                     "temp_expires_at = datetime('now', ?) WHERE id = ?", (salt, digest, f"+{temp_days} days", user_id))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        return pw

    def account_state(u) -> dict:
        """État d'un compte, montré à celui qui l'administre : actif, jamais connecté, provisoire à changer, expiré."""
        if not u["must_change_password"]:
            return {"state": "actif", "last_login_at": u["last_login_at"]}
        expired = conn.execute("SELECT ? < datetime('now')", (u["temp_expires_at"] or "",)).fetchone()[0] == 1
        state = "provisoire_expire" if expired else "jamais_connecte" if not u["last_login_at"] else "a_changer"
        return {"state": state, "last_login_at": u["last_login_at"]}

    @app.post("/api/login")
    def login(body: LoginIn, request: Request, response: Response):
        account = (body.restaurant or "", body.name)
        ip = request.client.host if request.client else "inconnue"
        key = (*account, ip)
        prune_attempts()
        now = time.time()
        recent = [t for t in ip_failures.get(ip, []) if t > now - IP_WINDOW]
        if recent:
            ip_failures[ip] = recent
        else:
            ip_failures.pop(ip, None)
        if len(recent) >= IP_MAX_FAILURES:   # quelqu'un essaie beaucoup de comptes depuis la même adresse
            security_log.warning("connexions bloquées pour l'adresse %s (%d échecs)", ip, len(recent))
            raise HTTPException(429, "Trop d'essais depuis cette adresse. Réessayez dans quelques minutes.")
        # Plafond du compte, toutes adresses confondues : freine une attaque répartie sur beaucoup d'adresses.
        on_account = [t for t in account_failures.get(account, []) if t > now - IP_WINDOW]
        if on_account:
            account_failures[account] = on_account
        else:
            account_failures.pop(account, None)
        if len(on_account) >= ACCOUNT_MAX_FAILURES:
            security_log.warning("connexions bloquées pour le compte %r (%d échecs, plusieurs adresses)", account, len(on_account))
            raise HTTPException(429, "Trop d'essais sur ce compte. Réessayez dans quelques minutes.")
        # Blocage par (compte, adresse) : celui qui se trompe est bloqué, pas le vrai propriétaire qui écrit d'ailleurs.
        count, until, _ = failures.get(key, (0, 0.0, 0.0))
        if until > now:
            raise HTTPException(429, "Trop d'essais, réessayez dans quelques minutes")
        if until:   # le blocage est terminé : on repart de zéro
            failures.pop(key, None)
            count = 0
        user = None
        if body.restaurant:
            user = conn.execute(
                "SELECT u.* FROM users u JOIN restaurants r ON r.id = u.restaurant_id "
                "WHERE r.slug = ? AND u.name = ? AND u.active = 1 AND u.deleted_at IS NULL", (body.restaurant, body.name)).fetchone()
        else:
            user = conn.execute(
                "SELECT * FROM users WHERE restaurant_id IS NULL AND name = ? AND active = 1 AND deleted_at IS NULL",
                (body.name,)).fetchone()
        if user:
            ok = verify_password(body.password, user["pw_salt"], user["pw_hash"])
        else:  # inconnu : même temps de calcul, pour ne pas révéler quels comptes existent
            verify_password(body.password, "00" * 16, "00" * 32)
            ok = False
        if not ok:
            count += 1
            failures[key] = (count, now + ADDRESS_BLOCK_SECONDS if count >= ADDRESS_MAX_FAILURES else 0.0, now)
            account_failures.setdefault(account, []).append(now)
            ip_failures.setdefault(ip, []).append(now)
            security_log.warning("connexion échouée : restaurant=%r nom=%r adresse=%s", body.restaurant, body.name, ip)
            raise HTTPException(401, "Restaurant, nom ou mot de passe incorrect")
        failures.pop(key, None)
        if user["must_change_password"] and user["temp_expires_at"] and conn.execute(
                "SELECT ? < datetime('now')", (user["temp_expires_at"],)).fetchone()[0]:
            raise HTTPException(401, "Ce mot de passe provisoire a expiré. Demandez-en un nouveau à la personne qui a créé votre compte.")
        if user["restaurant_id"] and not conn.execute(
                "SELECT active FROM restaurants WHERE id = ?", (user["restaurant_id"],)).fetchone()[0]:
            raise HTTPException(403, "Ce restaurant est suspendu. Contactez le support.")
        token, digest = new_token()
        with tx():
            conn.execute("DELETE FROM sessions WHERE created_at < datetime('now', ?)", (f"-{SESSION_HOURS + 1} hours",))  # ménage
            conn.execute("INSERT INTO sessions(token_hash, user_id) VALUES (?, ?)", (digest, user["id"]))
            conn.execute("UPDATE users SET last_login_at = datetime('now') WHERE id = ?", (user["id"],))
            if user["must_change_password"]:   # le provisoire ne sert qu'à choisir son vrai mot de passe : une heure pour le faire
                conn.execute("UPDATE users SET temp_expires_at = datetime('now', '+1 hours') WHERE id = ?", (user["id"],))
        response.set_cookie("staff_session", token, httponly=True, samesite="strict", secure=not dev_mode,
                            max_age=SESSION_HOURS * 3600)
        return {"name": user["name"], "role": user["role"], "must_change_password": bool(user["must_change_password"])}

    @app.post("/api/logout")
    def logout(response: Response, staff_session: str | None = Cookie(default=None)):
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(staff_session or ""),))
        conn.commit()
        response.delete_cookie("staff_session")
        return {"ok": True}

    @app.get("/api/me")
    def me(user: sqlite3.Row = Depends(user_from_cookie)):
        ident = identity(user["restaurant_id"]) if user["restaurant_id"] else None
        return {"name": user["name"], "role": user["role"], "must_change_password": bool(user["must_change_password"]),
                "restaurant": {"slug": ident["slug"], "name": ident["name"], "logo": ident["logo"],
                               "color": ident["theme"]["light"]["accent"], "theme": ident["theme"]} if ident else None}

    @app.post("/api/me/password")
    def change_own_password(body: ChangePasswordIn, request: Request, user: sqlite3.Row = Depends(user_from_cookie),
                            staff_session: str | None = Cookie(default=None)):
        """Chacun change SON mot de passe, quand il veut (patron, caissier, cuisine, administrateur). Obligatoire à la
        première connexion. Il faut connaître l'actuel (ou le provisoire). Les autres appareils sont déconnectés."""
        ip = request.client.host if request.client else "inconnue"
        key = ("moi", str(user["id"]))
        count, until, _ = failures.get(key, (0, 0.0, 0.0))
        if until > time.time():
            raise HTTPException(429, "Trop d'essais, réessayez dans quelques minutes")
        if until:   # le blocage est terminé : on repart de zéro
            count = 0
        if not verify_password(body.current_password, user["pw_salt"], user["pw_hash"]):
            failures[key] = (count + 1, time.time() + 300 if count + 1 >= 5 else 0.0, time.time())
            security_log.warning("changement de mot de passe refusé (mot de passe actuel faux) : compte %s depuis %s", user["id"], ip)
            raise HTTPException(400, "Le mot de passe actuel est incorrect")
        failures.pop(key, None)
        if body.new_password == body.current_password:
            raise HTTPException(400, "Choisissez un mot de passe différent de l'actuel")
        reason = check_password(user["name"], body.new_password)
        if reason:
            raise HTTPException(400, reason)
        salt, digest = hash_password(body.new_password)
        with tx():
            conn.execute("UPDATE users SET pw_salt = ?, pw_hash = ?, must_change_password = 0, temp_expires_at = NULL, "
                         "password_changed_at = datetime('now') WHERE id = ?", (salt, digest, user["id"]))
            conn.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?", (user["id"], token_hash(staff_session or "")))
        return {"ok": True}

    # --- Comptes du personnel (patron, dans son restaurant) ----------------
    def own_user(user_id: int, actor: sqlite3.Row) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM users WHERE id = ? AND restaurant_id = ? AND deleted_at IS NULL",
                           (user_id, actor["restaurant_id"])).fetchone()
        if not row:
            raise HTTPException(404, "Compte introuvable")
        return row

    @app.post("/api/users")
    def create_user(body: UserIn, actor: sqlite3.Row = Depends(require())):
        """Crée un compte. Le mot de passe provisoire est GÉNÉRÉ par le système et renvoyé UNE SEULE FOIS :
        le patron le transmet à la personne, qui devra le remplacer à sa première connexion."""
        if body.role not in STAFF_ROLES:
            raise HTTPException(400, f"Rôle inconnu (attendu : {', '.join(STAFF_ROLES)})")
        try:
            with tx():
                cur = conn.execute("INSERT INTO users(restaurant_id, name, role, pw_salt, pw_hash) VALUES (?,?,?,?,?)",
                                   (actor["restaurant_id"], body.name, body.role, "", ""))
                pw = issue_temp_password(cur.lastrowid, body.name, body.role)
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Ce nom existe déjà")
        return {"id": cur.lastrowid, "name": body.name, "role": body.role, "temporary_password": pw, "expires_in_days": temp_days}

    @app.get("/api/users")
    def list_users(actor: sqlite3.Row = Depends(require())):
        rows = conn.execute("SELECT id, name, role, active, must_change_password, temp_expires_at, last_login_at FROM users "
                            "WHERE restaurant_id = ? AND deleted_at IS NULL ORDER BY name", (actor["restaurant_id"],)).fetchall()
        return [{"id": r["id"], "name": r["name"], "role": r["role"], "active": r["active"], **account_state(r)} for r in rows]

    @app.post("/api/users/{user_id}/reactivate")
    def reactivate_user(user_id: int, actor: sqlite3.Row = Depends(require())):
        own_user(user_id, actor)
        conn.execute("UPDATE users SET active = 1 WHERE id = ?", (user_id,))
        conn.commit()
        return {"ok": True}

    @app.post("/api/users/{user_id}/reset-password")
    def reset_password(user_id: int, actor: sqlite3.Row = Depends(require())):
        """Mot de passe oublié : le système génère un NOUVEAU provisoire (renvoyé une seule fois), que la personne devra
        remplacer. Personne, pas même le patron, ne connaît jamais le vrai mot de passe de quelqu'un d'autre."""
        target = own_user(user_id, actor)
        if user_id == actor["id"]:
            raise HTTPException(400, "Pour votre propre mot de passe, utilisez « Changer mon mot de passe »")
        with tx():
            pw = issue_temp_password(user_id, target["name"], target["role"])
        return {"temporary_password": pw, "expires_in_days": temp_days}

    def delete_account(user_id: int) -> bool:
        """Supprime un compte pour de bon. À appeler dans une transaction. Renvoie True si l'historique a été conservé.
        Sans historique d'encaissement, la ligne disparaît. Avec un historique, elle est GARDÉE (on doit toujours savoir
        qui a pris quel argent) mais le compte devient inutilisable pour toujours, son nom est libéré, et l'historique
        l'affiche sous la forme « awa (supprimé) »."""
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        used = conn.execute("SELECT 1 FROM orders WHERE cash_by = ? OR cash_received_by = ? LIMIT 1", (user_id, user_id)).fetchone()
        if not used:
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            return False
        u = conn.execute("SELECT name, restaurant_id FROM users WHERE id = ?", (user_id,)).fetchone()
        label = f"{u['name']} (supprimé)"
        if conn.execute("SELECT 1 FROM users WHERE COALESCE(restaurant_id, 0) = COALESCE(?, 0) AND name = ?", (u["restaurant_id"], label)).fetchone():
            label = f"{u['name']} (supprimé {user_id})"
        conn.execute("UPDATE users SET active = 0, deleted_at = datetime('now'), name = ?, pw_salt = '', pw_hash = '', "
                     "must_change_password = 0, temp_expires_at = NULL WHERE id = ?", (label, user_id))
        return True

    @app.delete("/api/users/{user_id}")
    def delete_user(user_id: int, actor: sqlite3.Row = Depends(require())):
        """Le patron supprime un compte de son équipe. Définitif : pour une absence, préférez « Désactiver »."""
        target = own_user(user_id, actor)
        if user_id == actor["id"]:
            raise HTTPException(400, "Vous ne pouvez pas supprimer votre propre compte")
        with tx():
            kept = delete_account(user_id)
        security_log.info("compte supprimé : %s (%s) par %s", target["name"], target["role"], actor["name"])
        return {"ok": True, "history_kept": kept}

    @app.post("/api/users/{user_id}/deactivate")
    def deactivate_user(user_id: int, actor: sqlite3.Row = Depends(require())):
        own_user(user_id, actor)
        if user_id == actor["id"]:
            raise HTTPException(400, "Vous ne pouvez pas désactiver votre propre compte")
        conn.execute("UPDATE users SET active = 0 WHERE id = ?", (user_id,))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.commit()
        return {"ok": True}

    # --- Menu du restaurant (patron) ---------------------------------------
    def own_category(category_id: int | None, rid: int) -> None:
        if category_id is not None and not conn.execute(
                "SELECT 1 FROM categories WHERE id = ? AND restaurant_id = ?", (category_id, rid)).fetchone():
            raise HTTPException(400, "Catégorie introuvable")

    ITEM_COLS = "id, name, price, available, description, category_id, photo_version, photo IS NOT NULL AS has_photo"

    def item_out(r) -> dict:
        d = dict(r)
        d["available"] = bool(d["available"])
        d["photo"] = f"/media/dish/{d['id']}?v={d['photo_version']}" if d.pop("has_photo") else None
        d.pop("photo_version")
        return d

    @app.get("/api/menu/items")
    def menu_items(actor: sqlite3.Row = Depends(require())):
        rows = conn.execute(f"SELECT {ITEM_COLS} FROM menu_items WHERE restaurant_id = ? ORDER BY id",
                            (actor["restaurant_id"],)).fetchall()
        return [item_out(r) for r in rows]

    @app.post("/api/menu/items")
    def add_menu_item(body: ItemIn, actor: sqlite3.Row = Depends(require())):
        own_category(body.category_id, actor["restaurant_id"])
        with tx():
            cur = conn.execute(
                "INSERT INTO menu_items(restaurant_id, name, price, description, category_id) VALUES (?,?,?,?,?)",
                (actor["restaurant_id"], body.name.strip(), body.price, body.description.strip(), body.category_id))
        return item_out(conn.execute(f"SELECT {ITEM_COLS} FROM menu_items WHERE id = ?", (cur.lastrowid,)).fetchone())

    @app.patch("/api/menu/items/{item_id}")
    def edit_menu_item(item_id: int, body: ItemPatch, actor: sqlite3.Row = Depends(require())):
        row = conn.execute(f"SELECT {ITEM_COLS} FROM menu_items WHERE id = ? AND restaurant_id = ?",
                           (item_id, actor["restaurant_id"])).fetchone()
        if not row:
            raise HTTPException(404, "Plat introuvable")
        name = body.name.strip() if body.name is not None else row["name"]
        price = body.price if body.price is not None else row["price"]
        avail = int(body.available) if body.available is not None else row["available"]
        desc = body.description.strip() if body.description is not None else row["description"]
        cat = body.category_id if "category_id" in body.model_fields_set else row["category_id"]
        own_category(cat, actor["restaurant_id"])
        with tx():
            conn.execute("UPDATE menu_items SET name=?, price=?, available=?, description=?, category_id=? WHERE id=?",
                         (name, price, avail, desc, cat, item_id))
        return item_out(conn.execute(f"SELECT {ITEM_COLS} FROM menu_items WHERE id = ?", (item_id,)).fetchone())

    async def read_upload(request: Request) -> bytes:
        if int(request.headers.get("content-length") or 0) > 6_000_000:
            raise HTTPException(413, "Image trop lourde (5 Mo maximum)")
        return await request.body()

    @app.post("/api/menu/items/{item_id}/photo")
    async def set_item_photo(item_id: int, request: Request, actor: sqlite3.Row = Depends(require())):
        """Corps de la requête = le fichier image (PNG, JPEG ou WebP). Redimensionné et nettoyé."""
        if not conn.execute("SELECT 1 FROM menu_items WHERE id = ? AND restaurant_id = ?",
                            (item_id, actor["restaurant_id"])).fetchone():
            raise HTTPException(404, "Plat introuvable")
        try:
            photo = clean_photo(await read_upload(request))
        except BadImage as e:
            raise HTTPException(400, str(e))
        with tx():
            conn.execute("UPDATE menu_items SET photo = ?, photo_version = photo_version + 1 WHERE id = ?", (photo, item_id))
        return item_out(conn.execute(f"SELECT {ITEM_COLS} FROM menu_items WHERE id = ?", (item_id,)).fetchone())

    @app.delete("/api/menu/items/{item_id}/photo")
    def delete_item_photo(item_id: int, actor: sqlite3.Row = Depends(require())):
        with tx():
            cur = conn.execute("UPDATE menu_items SET photo = NULL, photo_version = photo_version + 1 "
                               "WHERE id = ? AND restaurant_id = ?", (item_id, actor["restaurant_id"]))
        if cur.rowcount != 1:
            raise HTTPException(404, "Plat introuvable")
        return {"ok": True}

    @app.get("/api/menu/categories")
    def list_categories(actor: sqlite3.Row = Depends(require())):
        rows = conn.execute("SELECT id, name, position FROM categories WHERE restaurant_id = ? ORDER BY position, id",
                            (actor["restaurant_id"],)).fetchall()
        return [dict(r) for r in rows]

    @app.post("/api/menu/categories")
    def add_category(body: CategoryIn, actor: sqlite3.Row = Depends(require())):
        rid = actor["restaurant_id"]
        if conn.execute("SELECT COUNT(*) FROM categories WHERE restaurant_id = ?", (rid,)).fetchone()[0] >= 30:
            raise HTTPException(400, "30 catégories au maximum")
        pos = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM categories WHERE restaurant_id = ?", (rid,)).fetchone()[0]
        with tx():
            cur = conn.execute("INSERT INTO categories(restaurant_id, name, position) VALUES (?,?,?)", (rid, body.name.strip(), pos))
        return {"id": cur.lastrowid, "name": body.name.strip(), "position": pos}

    @app.patch("/api/menu/categories/{category_id}")
    def rename_category(category_id: int, body: CategoryIn, actor: sqlite3.Row = Depends(require())):
        with tx():
            cur = conn.execute("UPDATE categories SET name = ? WHERE id = ? AND restaurant_id = ?",
                               (body.name.strip(), category_id, actor["restaurant_id"]))
        if cur.rowcount != 1:
            raise HTTPException(404, "Catégorie introuvable")
        return {"id": category_id, "name": body.name.strip()}

    @app.delete("/api/menu/categories/{category_id}")
    def delete_category(category_id: int, actor: sqlite3.Row = Depends(require())):
        """Les plats de la catégorie ne sont pas supprimés : ils passent « sans catégorie »."""
        rid = actor["restaurant_id"]
        with tx():
            conn.execute("UPDATE menu_items SET category_id = NULL WHERE category_id = ? AND restaurant_id = ?", (category_id, rid))
            cur = conn.execute("DELETE FROM categories WHERE id = ? AND restaurant_id = ?", (category_id, rid))
        if cur.rowcount != 1:
            raise HTTPException(404, "Catégorie introuvable")
        return {"ok": True}

    @app.put("/api/menu/categories/order")
    def order_categories(body: CategoryOrderIn, actor: sqlite3.Row = Depends(require())):
        rid = actor["restaurant_id"]
        mine = {r[0] for r in conn.execute("SELECT id FROM categories WHERE restaurant_id = ?", (rid,))}
        if set(body.ids) != mine or len(body.ids) != len(mine):
            raise HTTPException(400, "La liste doit contenir toutes vos catégories, une seule fois")
        with tx():
            conn.executemany("UPDATE categories SET position = ? WHERE id = ?", [(i + 1, cid) for i, cid in enumerate(body.ids)])
        return {"ok": True}

    # --- Identité du restaurant (patron) : logo, nom, couleur, mode de service ----------
    @app.get("/api/restaurant")
    def get_restaurant(actor: sqlite3.Row = Depends(require())):
        return identity(actor["restaurant_id"])

    @app.put("/api/restaurant")
    def update_restaurant(body: RestaurantPatch, actor: sqlite3.Row = Depends(require())):
        rid = actor["restaurant_id"]
        sets, vals = [], []
        if body.name is not None:
            sets.append("name = ?"); vals.append(body.name.strip())
        if body.service_mode is not None:
            sets.append("service_mode = ?"); vals.append(body.service_mode)
        if "brand_color" in body.model_fields_set:   # null = automatique
            try:
                color = normalize_color(body.brand_color) if body.brand_color else None
            except ValueError as e:
                raise HTTPException(400, str(e))
            sets.append("brand_color = ?"); vals.append(color)
        if sets:
            with tx():
                conn.execute(f"UPDATE restaurants SET {', '.join(sets)} WHERE id = ?", (*vals, rid))
        return identity(rid)

    @app.post("/api/restaurant/logo")
    async def set_logo(request: Request, actor: sqlite3.Row = Depends(require())):
        """Corps de la requête = le fichier du logo. La couleur du restaurant en est déduite automatiquement
        (sauf si le patron en a choisi une)."""
        try:
            logo, color = clean_logo(await read_upload(request))
        except BadImage as e:
            raise HTTPException(400, str(e))
        with tx():
            conn.execute("UPDATE restaurants SET logo = ?, logo_color = ?, logo_version = logo_version + 1 WHERE id = ?",
                         (logo, color, actor["restaurant_id"]))
        return identity(actor["restaurant_id"])

    @app.delete("/api/restaurant/logo")
    def delete_logo(actor: sqlite3.Row = Depends(require())):
        with tx():
            conn.execute("UPDATE restaurants SET logo = NULL, logo_color = NULL, logo_version = logo_version + 1 WHERE id = ?",
                         (actor["restaurant_id"],))
        return identity(actor["restaurant_id"])

    @app.get("/api/theme")
    def theme_preview(color: str, _: sqlite3.Row = Depends(require())):
        """Aperçu : le thème que donnerait cette couleur (même calcul que pour le client)."""
        try:
            return make_theme(color)
        except ValueError as e:
            raise HTTPException(400, str(e))

    # --- Images publiques (logo, photos de plats) : non sensibles, versionnées donc mises en cache ----
    IMAGE_HEADERS = {"Cache-Control": "public, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"}

    @app.get("/media/logo/{slug}")
    def media_logo(slug: str):
        row = conn.execute("SELECT logo FROM restaurants WHERE slug = ?", (slug,)).fetchone()
        if not row or row["logo"] is None:
            raise HTTPException(404)
        return Response(row["logo"], media_type="image/png", headers=IMAGE_HEADERS)

    @app.get("/media/dish/{item_id}")
    def media_dish(item_id: int):
        row = conn.execute("SELECT photo FROM menu_items WHERE id = ?", (item_id,)).fetchone()
        if not row or row["photo"] is None:
            raise HTTPException(404)
        return Response(row["photo"], media_type="image/jpeg", headers=IMAGE_HEADERS)

    # --- Cartes QR du restaurant (patron) ----------------------------------
    @app.get("/api/cards")
    def list_cards(actor: sqlite3.Row = Depends(require())):
        rows = conn.execute("SELECT number FROM cards WHERE restaurant_id = ? ORDER BY number",
                            (actor["restaurant_id"],)).fetchall()
        return [r["number"] for r in rows]

    def add_cards(restaurant_id: int, count: int) -> list[int]:
        start = conn.execute("SELECT COALESCE(MAX(number), 0) FROM cards WHERE restaurant_id = ?",
                             (restaurant_id,)).fetchone()[0]
        nums = list(range(start + 1, start + count + 1))
        conn.executemany("INSERT INTO cards(restaurant_id, number, token) VALUES (?,?,?)",
                         [(restaurant_id, n, secrets.token_urlsafe(24)) for n in nums])
        return nums

    @app.post("/api/cards")
    def new_cards(body: CardsIn, actor: sqlite3.Row = Depends(require())):
        with tx():
            nums = add_cards(actor["restaurant_id"], body.count)
        return nums

    @app.get("/api/cards/{number}/qr.png")
    def card_qr(number: int, request: Request, actor: sqlite3.Row = Depends(require())):
        card = conn.execute("SELECT token FROM cards WHERE restaurant_id = ? AND number = ?",
                            (actor["restaurant_id"], number)).fetchone()
        if not card:
            raise HTTPException(404, "Carte inconnue")
        base = os.getenv("BASE_URL") or str(request.base_url)
        logo = conn.execute("SELECT logo FROM restaurants WHERE id = ?", (actor["restaurant_id"],)).fetchone()["logo"]
        return Response(qr_png(f"{base.rstrip('/')}/c/{card['token']}", logo), media_type="image/png")

    def new_code() -> str:
        return "".join(secrets.choice(CODE_ALPHABET) for _ in range(4))

    @app.get("/api/cards/{number}/link")
    def card_link(number: int, request: Request, actor: sqlite3.Row = Depends(require())):
        """Le lien que contient le QR code de la carte : à envoyer à quelqu'un qui ne peut pas scanner l'écran."""
        card = conn.execute("SELECT token FROM cards WHERE restaurant_id = ? AND number = ?",
                            (actor["restaurant_id"], number)).fetchone()
        if not card:
            raise HTTPException(404, "Carte inconnue")
        base = (base_url or str(request.base_url)).rstrip("/")
        return {"url": f"{base}/c/{card['token']}"}

    # --- Client (sans compte) ----------------------------------------------
    def current_card(token: str | None) -> sqlite3.Row:
        row = conn.execute(
            "SELECT c.*, r.active FROM cards c JOIN restaurants r ON r.id = c.restaurant_id "
            "WHERE c.token = ?", (token or "",)).fetchone()
        if not row:
            raise HTTPException(401, "Scannez le QR code de votre carte")
        if not row["active"]:
            raise HTTPException(403, "Ce restaurant n'est pas disponible")
        return row

    def message_page(title: str, text: str, status: int) -> HTMLResponse:
        html = ('<!doctype html><html lang="fr"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1"><title>' + title + '</title>'
                '<style>body{font:18px/1.5 system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;'
                'margin:0;padding:24px;text-align:center;color:#17202b;background:#f4f6f8}'
                'main{max-width:22rem}h1{font-size:1.4rem}</style></head><body><main><h1>' + title +
                '</h1><p>' + text + '</p></main></body></html>')
        return HTMLResponse(html, status_code=status, headers={"Cache-Control": "no-store"})

    @app.get("/c/{token}", response_class=HTMLResponse)
    def scan(token: str, sid: str | None = Cookie(default=None)):
        """Scan du QR : retient la carte, identifie le téléphone, et affiche la page du client. Aucun verrou."""
        card = conn.execute(
            "SELECT c.number, r.active FROM cards c JOIN restaurants r ON r.id = c.restaurant_id "
            "WHERE c.token = ?", (token,)).fetchone()
        if not card:
            return message_page("QR code inconnu", "Ce QR code n'est pas reconnu. Demandez de l'aide au personnel.", 404)
        if not card["active"]:
            return message_page("Restaurant indisponible", "Ce restaurant n'accepte pas de commandes pour le moment.", 403)
        resp = FileResponse(STATIC / "client.html", headers={"Cache-Control": "no-store"})
        # Cookies « secure » dès la production (HTTPS) ; jamais lisibles par le JavaScript de la page.
        resp.set_cookie("sid", sid or secrets.token_urlsafe(24), httponly=True, samesite="lax",
                        secure=not dev_mode, max_age=VISIT_HOURS * 3600 * 2)
        resp.set_cookie("card", token, httponly=True, samesite="lax", secure=not dev_mode,
                        max_age=VISIT_HOURS * 3600 * 2)
        return resp

    def drop_orders(ids: list[int]) -> None:
        """Supprime des commandes non payées avec leurs lignes et leurs tentatives de paiement abandonnées."""
        for oid in ids:
            conn.execute("DELETE FROM payments WHERE order_id = ? AND status IN ('created', 'failed')", (oid,))
            conn.execute("DELETE FROM order_items WHERE order_id = ?", (oid,))
            conn.execute("DELETE FROM orders WHERE id = ?", (oid,))

    def purge_stale() -> None:
        """Supprime les commandes jamais payées et jamais encaissées au bout de STALE_HOURS.
        Aucun argent en jeu : rien n'a été pris (et jamais une commande dont un paiement en ligne a abouti)."""
        with tx():
            ids = [r[0] for r in conn.execute(
                "SELECT id FROM orders WHERE status = 'en_attente_paiement' AND cash_received_by IS NULL "
                "AND created_at < datetime('now', ?) AND id NOT IN "
                "(SELECT order_id FROM payments WHERE status IN ('paid', 'paid_orphan'))", (f"-{stale_hours} hours",))]
            drop_orders(ids)

    @app.get("/api/client/session")
    def client_session(card: str | None = Cookie(default=None)):
        """Infos affichées en haut de la page du client."""
        c = current_card(card)
        ident = identity(c["restaurant_id"])
        rid = c["restaurant_id"]
        return {"restaurant": ident["name"], "card": c["number"], "mobile_money": mobile_ok(rid),
                "online_payment": online_ready(rid),
                "simulation": dev_mode and not online_ready(rid),  # l'écran propose alors un faux paiement de test
                "logo": ident["logo"], "theme": ident["theme"], "service_mode": ident["service_mode"]}

    @app.get("/api/client/menu")
    def client_menu(card: str | None = Cookie(default=None)):
        """Le menu prêt à afficher : plats groupés par catégorie, dans l'ordre choisi par le patron."""
        c = current_card(card)
        rid = c["restaurant_id"]
        cats = conn.execute("SELECT id, name FROM categories WHERE restaurant_id = ? ORDER BY position, id", (rid,)).fetchall()
        items = [item_out(r) for r in conn.execute(
            f"SELECT {ITEM_COLS} FROM menu_items WHERE restaurant_id = ? AND available = 1 ORDER BY id", (rid,))]
        groups = [{"id": cat["id"], "name": cat["name"], "items": [i for i in items if i["category_id"] == cat["id"]]} for cat in cats]
        loose = [i for i in items if i["category_id"] is None]
        if loose:
            groups.append({"id": None, "name": "Autres" if cats else None, "items": loose})
        return {"categories": [g for g in groups if g["items"]]}

    @app.get("/api/my-orders")
    def my_orders(sid: str | None = Cookie(default=None)):
        """Les commandes de CE téléphone pour la visite en cours, la plus récente d'abord."""
        purge_stale()
        refresh_online_payments(device_id=sid or "")
        rows = conn.execute(
            "SELECT id, card_number, total, status, pay_choice AS payment, created_at, paid_at, "
            "(cash_received_by IS NOT NULL) AS cash_received FROM orders "
            "WHERE device_id = ? AND created_at > datetime('now', ?) ORDER BY id DESC",
            (sid or "", f"-{VISIT_HOURS} hours")).fetchall()
        out = []
        for r in rows:
            o = dict(r)
            pending = o["status"] == "en_attente_paiement"
            o["cash_received"] = bool(o["cash_received"]) and pending
            o["can_cancel"] = pending and not o["cash_received"]  # avant que le caissier ait pris l'argent
            o["lines"] = [dict(x) for x in conn.execute(
                "SELECT name, price, qty FROM order_items WHERE order_id = ?", (o["id"],)).fetchall()]
            pay = conn.execute("SELECT pay_url FROM payments WHERE order_id = ? AND status = 'created' AND pay_url IS NOT NULL "
                               "AND created_at > datetime('now', '-30 minutes') ORDER BY id DESC", (o["id"],)).fetchone()
            o["pay_url"] = pay["pay_url"] if pending and pay else None   # reprendre un paiement déjà démarré
            o["payment_started"] = bool(pending and pay)
            out.append(o)
        return out

    @app.get("/api/menu")
    def menu(card: str | None = Cookie(default=None)):
        c = current_card(card)
        rows = conn.execute(f"SELECT {ITEM_COLS} FROM menu_items WHERE restaurant_id = ? AND available = 1 ORDER BY id",
                            (c["restaurant_id"],)).fetchall()
        return [item_out(r) for r in rows]

    @app.post("/api/orders")
    def create_order(body: OrderIn, request: Request, sid: str | None = Cookie(default=None),
                     card: str | None = Cookie(default=None)):
        """Crée la commande en attente de paiement. La cuisine ne la voit PAS."""
        if not sid:
            raise HTTPException(401, "Scannez le QR code de votre carte")
        c = current_card(card)
        if body.payment == "mobile_money" and not mobile_ok(c["restaurant_id"]):
            raise HTTPException(400, "Le paiement Mobile Money n'est pas encore disponible : payez en espèces à la caisse")
        purge_stale()
        waiting = conn.execute("SELECT COUNT(*) FROM orders WHERE device_id = ? AND status = 'en_attente_paiement'",
                               (sid,)).fetchone()[0]
        if waiting >= MAX_PENDING_PER_PHONE:
            raise HTTPException(429, f"Vous avez déjà {waiting} commandes à payer. Payez-les ou annulez-en une.")
        # Le cookie « sid » se change en une seconde : on plafonne aussi par carte et par restaurant.
        # Seules comptent les commandes de la dernière heure : un blocage ne dure donc jamais plus d'une heure.
        on_card = conn.execute("SELECT COUNT(*) FROM orders WHERE restaurant_id = ? AND card_number = ? "
                               "AND status = 'en_attente_paiement' AND created_at > datetime('now', ?)",
                               (c["restaurant_id"], c["number"], f"-{CARD_WINDOW_MINUTES} minutes")).fetchone()[0]
        if on_card >= MAX_PENDING_PER_CARD:
            raise HTTPException(429, "Cette carte a déjà trop de commandes à payer. Demandez de l'aide au personnel.")
        in_restaurant = conn.execute("SELECT COUNT(*) FROM orders WHERE restaurant_id = ? AND status = 'en_attente_paiement'",
                                     (c["restaurant_id"],)).fetchone()[0]
        if in_restaurant >= MAX_PENDING_PER_RESTAURANT:
            raise HTTPException(429, "Trop de commandes attendent d'être payées. Demandez de l'aide au personnel.")
        recent = conn.execute("SELECT COUNT(*) FROM orders WHERE device_id = ? AND created_at > datetime('now', '-10 minutes')",
                              (sid,)).fetchone()[0]
        if recent >= MAX_ORDERS_PER_10_MIN:
            raise HTTPException(429, "Trop de commandes en peu de temps. Patientez quelques minutes.")
        ip = request.client.host if request.client else "inconnue"
        now = time.time()
        ip_recent = [t for t in order_hits.get(ip, []) if t > now - 600]
        if len(ip_recent) >= MAX_ORDERS_PER_IP:
            order_hits[ip] = ip_recent
            raise HTTPException(429, "Trop de commandes depuis ce réseau en peu de temps. Patientez dix minutes, "
                                     "ou demandez de l'aide au personnel.")
        items, total = [], 0
        for line in body.lines:
            it = conn.execute(
                "SELECT id, name, price FROM menu_items WHERE id = ? AND restaurant_id = ? AND available = 1",
                (line.item_id, c["restaurant_id"])).fetchone()
            if not it:
                raise HTTPException(400, f"Article {line.item_id} indisponible")
            total += it["price"] * line.qty  # prix calculé côté serveur, jamais côté client
            items.append((it, line.qty))
        if total <= 0:   # ancien plat à 0 FCFA : jamais de montant nul vers le paiement
            raise HTTPException(400, "Le total de la commande est nul. Prévenez le personnel : le prix d'un plat est à corriger.")
        with tx():
            cur = conn.execute(
                "INSERT INTO orders(restaurant_id, card_number, device_id, total, pay_choice) VALUES (?,?,?,?,?)",
                (c["restaurant_id"], c["number"], sid, total, body.payment))
            oid = cur.lastrowid
            conn.executemany(
                "INSERT INTO order_items(order_id,item_id,name,price,qty) VALUES (?,?,?,?,?)",
                [(oid, it["id"], it["name"], it["price"], q) for it, q in items])
        order_hits[ip] = ip_recent + [now]
        prune_attempts()
        return {"order_id": oid, "total": total, "payment": body.payment, "status": "en_attente_paiement"}

    @app.get("/api/orders/{order_id}")
    def order_status(order_id: int, sid: str | None = Cookie(default=None)):
        refresh_online_payments(device_id=sid or "", order_id=order_id)
        row = conn.execute(
            "SELECT id, total, status, pay_choice AS payment, "
            "(cash_received_by IS NOT NULL) AS cash_received FROM orders WHERE id = ? AND device_id = ?",
            (order_id, sid or "")).fetchone()
        if not row:
            raise HTTPException(404, "Commande introuvable")
        out = dict(row)
        out["cash_received"] = bool(out["cash_received"]) and out["status"] == "en_attente_paiement"
        return out  # cash_received : le caissier a pris les espèces, le client peut saisir son code

    @app.post("/api/orders/{order_id}/payment")
    def change_payment_choice(order_id: int, body: PaymentChoiceIn, sid: str | None = Cookie(default=None)):
        """Le client change d'avis tant qu'il n'a pas payé (ex. le réseau Mobile Money ne répond pas).
        Impossible une fois que le caissier a pris les espèces."""
        owner = conn.execute("SELECT restaurant_id FROM orders WHERE id = ? AND device_id = ?", (order_id, sid or "")).fetchone()
        if body.payment == "mobile_money" and owner and not mobile_ok(owner["restaurant_id"]):
            raise HTTPException(400, "Le paiement Mobile Money n'est pas encore disponible")
        with tx():
            cur = conn.execute("UPDATE orders SET pay_choice = ? WHERE id = ? AND device_id = ? "
                               "AND status = 'en_attente_paiement' AND cash_received_by IS NULL",
                               (body.payment, order_id, sid or ""))
        if cur.rowcount != 1:
            raise HTTPException(404, "Commande introuvable, déjà payée ou déjà encaissée")
        return {"order_id": order_id, "payment": body.payment}

    # Un paiement « en cours » : adresse de paiement donnée il y a moins de 30 minutes, ou réservation de moins de
    # RESERVATION_SECONDS (une réservation plus ancienne est orpheline : le processus est mort avant l'appel au service).
    # Le paramètre « ? » qui suit la requête est le délai de réservation.
    LIVE_PAYMENT_SQL = ("status = 'created' AND created_at > datetime('now', '-30 minutes') "
                        "AND (pay_url IS NOT NULL OR created_at > datetime('now', ?))")

    @app.post("/api/orders/{order_id}/cancel")
    def cancel_order(order_id: int, sid: str | None = Cookie(default=None)):
        """Le client abandonne une commande non payée, tant que le caissier n'a pas pris l'argent."""
        # Vérification et suppression dans la même transaction verrouillée : une réservation de paiement ne peut
        # pas s'insérer entre les deux et laisser un paiement orphelin.
        conn.execute("BEGIN IMMEDIATE")
        try:
            ok = conn.execute("SELECT 1 FROM orders WHERE id = ? AND device_id = ? AND status = 'en_attente_paiement' "
                              "AND cash_received_by IS NULL", (order_id, sid or "")).fetchone()
            busy = conn.execute(f"SELECT 1 FROM payments WHERE order_id = ? AND (status = 'paid_orphan' OR ({LIVE_PAYMENT_SQL}))",
                                (order_id, f"-{RESERVATION_SECONDS} seconds")).fetchone() if ok else None
            if not ok or busy:
                conn.rollback()
            else:
                drop_orders([order_id])
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        if not ok:
            raise HTTPException(400, "Impossible d'annuler : commande introuvable, déjà encaissée ou déjà payée")
        if busy:   # un paiement en ligne est peut-être en train d'aboutir : on ne supprime pas la commande sous ses pieds
            raise HTTPException(400, "Un paiement est en cours pour cette commande. Attendez sa confirmation.")
        return {"order_id": order_id, "cancelled": True}

    @app.post("/api/orders/{order_id}/confirm-cash")
    def confirm_cash(order_id: int, body: CodeIn, sid: str | None = Cookie(default=None)):
        """Le client tape le code que le caissier lui a donné après paiement : la commande part en cuisine."""
        o = conn.execute(
            "SELECT status, restaurant_id, cash_received_by, cash_code, code_tries FROM orders "
            "WHERE id = ? AND device_id = ?", (order_id, sid or "")).fetchone()
        if not o:
            raise HTTPException(404, "Commande introuvable")
        if o["status"] != "en_attente_paiement":
            raise HTTPException(400, "Commande déjà payée")
        if o["cash_received_by"] is None:
            raise HTTPException(400, "Le caissier n'a pas encore encaissé votre paiement")
        if o["code_tries"] >= MAX_CODE_TRIES:
            raise HTTPException(429, "Trop d'essais : demandez un nouveau code au caissier")
        if re.sub(r"[\s-]", "", body.code).upper() != o["cash_code"]:
            with tx():
                conn.execute("UPDATE orders SET code_tries = code_tries + 1 WHERE id = ?", (order_id,))
            left = MAX_CODE_TRIES - o["code_tries"] - 1
            raise HTTPException(400, "Code incorrect" + (f" ({left} essai(s) restant(s))" if left else ". Demandez un nouveau code au caissier"))
        # Le paiement est attribué au caissier qui a pris les espèces, pas au client.
        if not mark_paid(order_id, "cash", o["cash_received_by"], o["restaurant_id"]):
            raise HTTPException(400, "Commande déjà payée")
        return {"order_id": order_id, "status": "payee"}

    # --- Paiement ------------------------------------------------------------
    def mark_paid(order_id: int, method: str, cash_by: int | None = None,
                  restaurant_id: int | None = None, commit: bool = True) -> bool:
        # Espèces : l'encaissement doit encore être en place. S'il a été annulé entre-temps, le code ne règle rien.
        received = " AND cash_received_by IS NOT NULL" if method == "cash" else ""
        cur = conn.execute(
            "UPDATE orders SET status='payee', paid_at=datetime('now'), payment_method=?, cash_by=? "
            "WHERE id=? AND status='en_attente_paiement' AND (? IS NULL OR restaurant_id = ?)" + received,
            (method, cash_by, order_id, restaurant_id, restaurant_id))
        if commit:
            conn.commit()
        return cur.rowcount == 1

    # --- Paiement en ligne -----------------------------------------------------------------------
    def reconcile(pay, force: bool = False) -> str:
        """Interroge le service de paiement (avec la clé du restaurant) et règle la commande si, et seulement si,
        la transaction est payée, pour le bon montant, dans la bonne devise. Renvoie l'état du paiement."""
        if pay["status"] != "created":
            return pay["status"]
        if pay["pay_url"] is None:   # simple réservation : le service de paiement n'a encore rien créé
            return "created"
        settings = pay_settings(pay["restaurant_id"])
        if not settings:
            return "created"
        try:
            provider, secret = provider_and_secret(settings)
            st = provider.fetch_status(secret, pay["reference"])
        except PaymentError as e:
            security_log.warning("vérification du paiement %s impossible : %s", pay["id"], e)
            with tx():
                conn.execute("UPDATE payments SET checked_at = datetime('now') WHERE id = ?", (pay["id"],))
            return "created"
        with tx():
            conn.execute("UPDATE payments SET checked_at = datetime('now') WHERE id = ?", (pay["id"],))
        if st.reference != pay["reference"]:   # le service répond pour une autre transaction : on ne s'y fie pas
            security_log.error("paiement %s : référence incohérente (%r)", pay["id"], st.reference)
            return "created"
        if st.state == "failed":
            with tx():
                conn.execute("UPDATE payments SET status = 'failed' WHERE id = ? AND status = 'created'", (pay["id"],))
            return "failed"
        if st.state != "paid":
            security_log.info("paiement %s : pas encore payé (statut du service : %s)", pay["id"], st.detail)
            return "created"
        # Devise : on refuse une devise DIFFÉRENTE, mais on accepte qu'elle ne soit pas précisée (nous avons créé la
        # transaction en XOF). Le montant, lui, doit toujours correspondre exactement.
        if st.amount != pay["amount"] or st.currency not in ("", pay["currency"]):
            # De l'argent est arrivé, mais pas ce qui était attendu : on ne règle PAS la commande, on le signale.
            security_log.error("paiement %s : montant ou devise inattendus (%s %s, attendu %s %s)",
                               pay["id"], st.amount, st.currency, pay["amount"], pay["currency"])
            with tx():
                conn.execute("UPDATE payments SET status = 'paid_orphan' WHERE id = ? AND status = 'created'", (pay["id"],))
            return "paid_orphan"
        # Une seule transaction : on réserve le paiement (« created » -> « paid »), puis on règle la commande.
        # Si une autre vérification (webhook, suivi du client) est passée avant nous, la réservation échoue
        # et on renvoie l'état qu'elle a écrit : elle ne peut jamais être écrasée.
        with tx():
            claimed = conn.execute("UPDATE payments SET status = 'paid', paid_at = datetime('now') "
                                   "WHERE id = ? AND status = 'created'", (pay["id"],)).rowcount == 1
            settled = claimed and mark_paid(pay["order_id"], "mobile_money", None, pay["restaurant_id"], commit=False)
            if claimed and not settled:
                conn.execute("UPDATE payments SET status = 'paid_orphan' WHERE id = ?", (pay["id"],))
        if not claimed:
            return conn.execute("SELECT status FROM payments WHERE id = ?", (pay["id"],)).fetchone()[0]
        if not settled:   # la commande était déjà réglée autrement (espèces…) : argent à rembourser, jamais ignoré
            security_log.error("paiement %s reçu pour la commande %s déjà réglée : à rembourser", pay["id"], pay["order_id"])
        return "paid" if settled else "paid_orphan"

    def refresh_online_payments(device_id: str, order_id: int | None = None) -> None:
        """Filet de sécurité si un webhook s'est perdu : le suivi de la commande revérifie (au plus toutes les 3 à 4 s)."""
        rows = conn.execute(
            "SELECT p.* FROM payments p JOIN orders o ON o.id = p.order_id "
            "WHERE o.device_id = ? AND o.status = 'en_attente_paiement' AND p.status = 'created' AND p.pay_url IS NOT NULL "
            "AND p.created_at > datetime('now', '-2 hours') AND (p.checked_at IS NULL OR p.checked_at <= datetime('now', '-3 seconds')) "
            "AND (? IS NULL OR p.order_id = ?)", (device_id, order_id, order_id)).fetchall()
        for pay in rows:
            reconcile(pay)

    @app.post("/api/payments/webhook/{slug}")
    async def payment_webhook(slug: str, request: Request):
        """Notification du service de paiement. Elle ne prouve RIEN : elle sert seulement à déclencher la vérification
        auprès du service lui-même. Réponses volontairement uniformes pour ne rien révéler."""
        r = conn.execute("SELECT id FROM restaurants WHERE slug = ?", (slug,)).fetchone()
        if r:   # seuls les restaurants qui existent sont comptés : un anonyme ne peut pas remplir la mémoire
            now = time.time()
            prune_attempts()
            hits = [t for t in wh_hits.get(slug, []) if t > now - 60]
            if len(hits) >= 60:
                raise HTTPException(429, "Trop de notifications")
            wh_hits[slug] = hits + [now]
        try:
            payload = json.loads(await request.body())
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise HTTPException(400, "Notification illisible")
        settings = pay_settings(r["id"]) if r else None
        if not settings or settings["provider"] not in app.state.providers:
            raise HTTPException(404, "Inconnu")
        ref = app.state.providers[settings["provider"]](settings["mode"]).reference_from_webhook(payload)
        pay = conn.execute("SELECT * FROM payments WHERE restaurant_id = ? AND provider = ? AND reference = ?",
                           (r["id"], settings["provider"], ref or "")).fetchone() if ref else None
        if not pay:
            security_log.warning("notification de paiement pour une transaction inconnue (restaurant %s)", slug)
            raise HTTPException(404, "Inconnu")
        return {"status": reconcile(pay, force=True)}

    @app.post("/api/orders/{order_id}/pay-mobile")
    def pay_mobile(order_id: int, request: Request, sid: str | None = Cookie(default=None),
                   card: str | None = Cookie(default=None)):
        """Démarre le paiement Mobile Money : renvoie la page de paiement du service où envoyer le client."""
        c = current_card(card)
        rid = c["restaurant_id"]
        o = conn.execute("SELECT total, status, pay_choice FROM orders WHERE id = ? AND device_id = ? AND restaurant_id = ?",
                         (order_id, sid or "", rid)).fetchone()
        if not o or o["status"] != "en_attente_paiement" or o["pay_choice"] != "mobile_money":
            raise HTTPException(400, "Cette commande ne peut pas être payée par Mobile Money")
        settings = pay_settings(rid)
        if not online_ready(rid):
            if dev_mode and mobile_master:
                return {"simulation": True}
            raise HTTPException(400, "Le paiement Mobile Money n'est pas disponible. Payez en espèces à la caisse.")
        if o["total"] <= 0:   # jamais de montant nul vers le service de paiement
            raise HTTPException(400, "Le total de la commande est nul. Prévenez le personnel : le prix d'un plat est à corriger.")
        now = time.time()
        failed = [t for t in pay_failures.get(order_id, []) if t > now - 600]
        if len(failed) >= MAX_PAY_FAILURES:   # chaque essai occupe un fil jusqu'à 8 s : on freine un service qui échoue
            pay_failures[order_id] = failed
            raise HTTPException(429, "Le paiement a échoué plusieurs fois. Patientez dix minutes, ou payez en espèces à la caisse.")
        # Réservation : on écrit d'abord une ligne « created » sans adresse de paiement, DANS une transaction qui
        # verrouille la base (BEGIN IMMEDIATE). Une requête simultanée voit cette ligne et n'ouvre pas un second paiement.
        reserved = secrets.token_hex(16)
        conn.execute("BEGIN IMMEDIATE")
        try:
            # Le statut est relu ici, sous verrou : la commande a pu être payée ou annulée depuis la première lecture.
            now_o = conn.execute("SELECT total, status, pay_choice FROM orders WHERE id = ? AND device_id = ? AND restaurant_id = ?",
                                 (order_id, sid or "", rid)).fetchone()
            if not now_o or now_o["status"] != "en_attente_paiement" or now_o["pay_choice"] != "mobile_money":
                conn.commit()
                raise HTTPException(400, "Cette commande ne peut pas être payée par Mobile Money")
            o = now_o
            conn.execute("DELETE FROM payments WHERE order_id = ? AND status = 'created' AND pay_url IS NULL "
                         "AND created_at <= datetime('now', ?)", (order_id, f"-{RESERVATION_SECONDS} seconds"))   # réservation abandonnée
            again = conn.execute("SELECT pay_url FROM payments WHERE order_id = ? AND status = 'created' "
                                 "AND created_at > datetime('now', '-30 minutes') ORDER BY pay_url IS NULL, id DESC",
                                 (order_id,)).fetchone()
            if again and again["pay_url"]:   # un paiement est déjà ouvert : on n'en crée pas un second
                conn.commit()
                return {"pay_url": again["pay_url"]}
            if again:   # une autre requête est en train d'ouvrir le paiement
                conn.commit()
                raise HTTPException(409, "Un paiement est en cours d'ouverture. Patientez quelques secondes, puis réessayez.")
            if conn.execute("SELECT COUNT(*) FROM payments WHERE order_id = ? AND created_at > datetime('now', '-1 hour')",
                            (order_id,)).fetchone()[0] >= 5:
                conn.commit()
                raise HTTPException(429, "Trop de tentatives de paiement. Réessayez plus tard ou payez en espèces.")
            pid = conn.execute("INSERT INTO payments(restaurant_id, order_id, provider, reference, pay_url, amount, currency) "
                               "VALUES (?,?,?,?,NULL,?,?)", (rid, order_id, settings["provider"], f"reserve-{reserved}",
                                                             o["total"], CURRENCY)).lastrowid
            conn.commit()
        except HTTPException:
            raise
        except Exception:
            conn.rollback()
            raise
        public = (base_url or str(request.base_url)).rstrip("/")
        try:
            provider, secret = provider_and_secret(settings)
            charge = provider.create_charge(secret, amount=o["total"], description=f"Commande n°{order_id}",
                                            return_url=f"{public}/c/{card}")
        except Exception as e:   # PaymentError, mais aussi toute autre erreur inattendue : jamais de 500 muet
            with tx():   # la réservation ne doit pas bloquer la commande
                conn.execute("DELETE FROM payments WHERE id = ? AND pay_url IS NULL", (pid,))
            pay_failures[order_id] = [t for t in pay_failures.get(order_id, []) if t > time.time() - 600] + [time.time()]
            prune_attempts()
            if isinstance(e, PaymentError):
                security_log.warning("création du paiement impossible (restaurant %s) : %s", rid, e)
            else:   # on ne journalise que le type : le message d'une erreur inattendue pourrait contenir un secret
                security_log.error("création du paiement : erreur inattendue (restaurant %s) : %s", rid, type(e).__name__)
            raise HTTPException(502, "Le service de paiement ne répond pas. Réessayez, ou payez en espèces à la caisse.")
        except BaseException:
            with tx():
                conn.execute("DELETE FROM payments WHERE id = ? AND pay_url IS NULL", (pid,))
            raise
        with tx():
            conn.execute("UPDATE payments SET reference = ?, pay_url = ? WHERE id = ?", (charge.reference, charge.pay_url, pid))
        return {"pay_url": charge.pay_url}

    # --- Réglages de paiement du restaurant (patron) : clés chiffrées, jamais renvoyées -------------
    def settings_view(rid: int, request: Request) -> dict:
        s_ = pay_settings(rid)
        slug = conn.execute("SELECT slug FROM restaurants WHERE id = ?", (rid,)).fetchone()[0]
        public = (base_url or str(request.base_url)).rstrip("/")
        return {"configured": bool(s_), "provider": s_["provider"] if s_ else None, "mode": s_["mode"] if s_ else None,
                "key_hint": s_["key_hint"] if s_ else None, "enabled": bool(s_ and s_["enabled"]),
                "key_unreadable": bool(s_ and not key_readable(s_)),
                "webhook_url": f"{public}/api/payments/webhook/{slug}", "providers": sorted(app.state.providers),
                "master_enabled": mobile_master}

    @app.get("/api/payments/settings")
    def get_pay_settings(request: Request, actor: sqlite3.Row = Depends(require())):
        return settings_view(actor["restaurant_id"], request)

    @app.put("/api/payments/settings")
    def put_pay_settings(body: PaySettingsIn, request: Request, actor: sqlite3.Row = Depends(require())):
        rid = actor["restaurant_id"]
        if body.provider not in app.state.providers:
            raise HTTPException(400, "Service de paiement inconnu")
        current = pay_settings(rid)
        changed = not current or current["provider"] != body.provider or current["mode"] != body.mode
        if body.secret_key is None and (not current or changed):
            raise HTTPException(400, "Indiquez la clé secrète de votre compte de paiement")
        if body.secret_key:   # une clé de test dans le mode « Réel » (ou l'inverse) : on refuse tout de suite, clairement
            kind = getattr(app.state.providers[body.provider](body.mode), "key_mode", lambda k: None)(body.secret_key)
            if kind and kind != body.mode:
                raise HTTPException(400, "Cette clé est une clé de TEST (sandbox) : choisissez le mode « Test »." if kind == "sandbox"
                                    else "Cette clé est une clé RÉELLE : choisissez le mode « Réel », ou utilisez la clé de test de votre compte sandbox.")
        secret_enc = box.encrypt(body.secret_key) if body.secret_key else current["secret_enc"]
        hint = body.secret_key[-4:] if body.secret_key else current["key_hint"]
        warning = None
        if body.enabled:   # on n'active jamais une clé que le service REFUSE ; une réponse inattendue ne bloque pas, elle prévient
            try:
                secret = body.secret_key or box.decrypt(current["secret_enc"])
                app.state.providers[body.provider](body.mode).check_key(secret)
            except (KeyRefused, ValueError) as e:
                raise HTTPException(400, f"Activation refusée : {e}")
            except PaymentError as e:
                security_log.warning("vérification de la clé non concluante (restaurant %s) : %s", rid, e)
                warning = (f"la vérification automatique n'a pas pu confirmer la clé ({e}). Ce n'est pas forcément un problème : "
                           "faites un paiement de test pour vérifier que tout fonctionne.")
        with tx():
            conn.execute(
                "INSERT INTO payment_settings(restaurant_id, provider, mode, secret_enc, key_hint, enabled) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(restaurant_id) DO UPDATE SET provider=excluded.provider, mode=excluded.mode, "
                "secret_enc=excluded.secret_enc, key_hint=excluded.key_hint, enabled=excluded.enabled, updated_at=datetime('now')",
                (rid, body.provider, body.mode, secret_enc, hint, int(body.enabled)))
        view = settings_view(rid, request)
        if warning:
            view["warning"] = warning
        return view

    @app.post("/api/payments/settings/test")
    def test_pay_settings(actor: sqlite3.Row = Depends(require())):
        """Vérifie que la clé enregistrée est acceptée par le service de paiement."""
        s_ = pay_settings(actor["restaurant_id"])
        if not s_:
            raise HTTPException(400, "Aucune clé enregistrée")
        try:
            provider, secret = provider_and_secret(s_)
            provider.check_key(secret)
        except PaymentError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.delete("/api/payments/settings")
    def delete_pay_settings(request: Request, actor: sqlite3.Row = Depends(require())):
        rid = actor["restaurant_id"]
        if conn.execute(f"SELECT 1 FROM payments WHERE restaurant_id = ? AND {LIVE_PAYMENT_SQL}",
                        (rid, f"-{RESERVATION_SECONDS} seconds")).fetchone():
            raise HTTPException(400, "Des paiements sont en cours : attendez qu'ils se terminent.")
        with tx():
            conn.execute("DELETE FROM payment_settings WHERE restaurant_id = ?", (rid,))
        return settings_view(rid, request)

    if dev_mode:
        @app.post("/api/payments/webhook")
        async def dev_payment_webhook(request: Request, x_signature: str = Header(default="")):
            """DÉVELOPPEMENT SEULEMENT : notification simulée, signée avec PAYMENT_SECRET. Absente en production."""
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

    # --- Caisse (espèces) -----------------------------------------------------
    @app.get("/api/cashier/pending")
    def pending_orders(user: sqlite3.Row = Depends(require("caissier"))):
        """Clients qui ont choisi les espèces et ne sont pas encore passés en cuisine. Le code n'apparaît
        qu'une fois les espèces encaissées : c'est le caissier qui le communique au client."""
        purge_stale()
        rows = conn.execute(
            "SELECT o.id, o.card_number, o.total, o.created_at, o.cash_received_at, o.cash_code AS code, "
            "u.name AS received_by, (o.cash_received_by = ?) AS mine "
            "FROM orders o LEFT JOIN users u ON u.id = o.cash_received_by "
            "WHERE o.restaurant_id = ? AND o.status = 'en_attente_paiement' AND o.pay_choice = 'cash' "
            "ORDER BY o.created_at", (user["id"], user["restaurant_id"])).fetchall()
        out = []
        for r in rows:
            r = dict(r)
            # Annuler un encaissement : celui qui l'a fait, ou le patron.
            r["can_undo"] = r["code"] is not None and (bool(r.pop("mine")) or user["role"] == "patron")
            out.append(r)
        return out

    def give_code(order_id: int, user: sqlite3.Row, renew: bool) -> str:
        """Crée (ou renouvelle) le code de la commande. Le code est unique parmi les commandes en attente."""
        for _ in range(5):
            code = new_code()
            try:
                with tx():
                    if renew:
                        cur = conn.execute(
                            "UPDATE orders SET cash_code = ?, code_tries = 0 WHERE id = ? AND restaurant_id = ? "
                            "AND status = 'en_attente_paiement' AND cash_received_by IS NOT NULL",
                            (code, order_id, user["restaurant_id"]))
                    else:  # ne réussit que pour le premier caissier : deux clics simultanés, un seul gagnant
                        cur = conn.execute(
                            "UPDATE orders SET cash_received_by = ?, cash_received_at = datetime('now'), "
                            "cash_code = ?, code_tries = 0 WHERE id = ? AND restaurant_id = ? "
                            "AND status = 'en_attente_paiement' AND pay_choice = 'cash' AND cash_received_by IS NULL",
                            (user["id"], code, order_id, user["restaurant_id"]))
                return code if cur.rowcount == 1 else ""
            except sqlite3.IntegrityError:
                continue  # même code qu'une autre commande en attente : on en tire un autre
        raise HTTPException(503, "Réessayez dans un instant")

    @app.post("/api/cashier/{order_id}/receive")
    def receive_cash(order_id: int, user: sqlite3.Row = Depends(require("caissier"))):
        """Le caissier a pris les espèces : son nom est enregistré et le code s'affiche pour le client.
        La commande ne part en cuisine que quand le client tape ce code."""
        o = conn.execute(
            "SELECT o.card_number, o.total, o.status, o.pay_choice, o.cash_received_by, u.name AS by_name "
            "FROM orders o LEFT JOIN users u ON u.id = o.cash_received_by "
            "WHERE o.id = ? AND o.restaurant_id = ?", (order_id, user["restaurant_id"])).fetchone()
        if not o:
            raise HTTPException(404, "Commande introuvable")
        if o["cash_received_by"] is not None:  # un collègue l'a déjà encaissée (même si le client n'a pas encore tapé son code)
            raise HTTPException(400, f"Déjà encaissée par {o['by_name']}")
        if o["status"] != "en_attente_paiement":
            raise HTTPException(404, "Commande introuvable ou déjà payée")
        if o["pay_choice"] != "cash":
            raise HTTPException(400, "Ce client a choisi de payer par Mobile Money")
        code = give_code(order_id, user, renew=False)
        if not code:
            raise HTTPException(400, "Déjà encaissée par un autre caissier")
        return {"order_id": order_id, "card_number": o["card_number"], "total": o["total"], "code": code}

    @app.post("/api/cashier/{order_id}/undo-receive")
    def undo_receive(order_id: int, user: sqlite3.Row = Depends(require("caissier"))):
        """Clic d'encaissement par erreur : la commande redevient « en attente », sans code.
        Possible tant que le client n'a pas validé son code. Réservé à celui qui a encaissé, et au patron."""
        o = conn.execute("SELECT status, cash_received_by FROM orders WHERE id = ? AND restaurant_id = ?",
                         (order_id, user["restaurant_id"])).fetchone()
        if not o:
            raise HTTPException(404, "Commande introuvable")
        if o["status"] != "en_attente_paiement":
            raise HTTPException(400, "Déjà envoyée en cuisine : impossible d'annuler")
        if o["cash_received_by"] is None:
            raise HTTPException(400, "Cette commande n'a pas été encaissée")
        if o["cash_received_by"] != user["id"] and user["role"] != "patron":
            raise HTTPException(403, "Seul le caissier qui a encaissé, ou le patron, peut annuler")
        with tx():
            cur = conn.execute(
                "UPDATE orders SET cash_received_by = NULL, cash_received_at = NULL, cash_code = NULL, code_tries = 0 "
                "WHERE id = ? AND status = 'en_attente_paiement' AND cash_received_by IS NOT NULL", (order_id,))
        if cur.rowcount != 1:  # le client a validé son code à l'instant
            raise HTTPException(400, "Déjà envoyée en cuisine : impossible d'annuler")
        return {"order_id": order_id, "status": "en_attente_paiement"}

    @app.post("/api/cashier/{order_id}/new-code")
    def new_cash_code(order_id: int, user: sqlite3.Row = Depends(require("caissier"))):
        """Le client s'est trompé trop de fois, ou n'a pas retenu son code : on en donne un nouveau."""
        code = give_code(order_id, user, renew=True)
        if not code:
            raise HTTPException(400, "Cette commande n'attend pas de code")
        return {"order_id": order_id, "code": code}

    # --- Cuisine ----------------------------------------------------------------
    @app.get("/api/kitchen")
    def kitchen(user: sqlite3.Row = Depends(require("cuisine"))):
        """Uniquement les commandes PAYÉES et pas encore servies."""
        orders = conn.execute(
            "SELECT id, card_number, status, paid_at FROM orders WHERE restaurant_id = ? "
            "AND status IN ('payee','en_preparation','prete') ORDER BY paid_at",
            (user["restaurant_id"],)).fetchall()
        out = []
        for o in orders:
            lines = conn.execute("SELECT name, qty FROM order_items WHERE order_id=?", (o["id"],)).fetchall()
            out.append({**dict(o), "lines": [dict(line) for line in lines]})
        return out

    @app.post("/api/kitchen/{order_id}/next")
    def advance(order_id: int, seen: str | None = None, user: sqlite3.Row = Depends(require("cuisine"))):
        """`seen` = l'étape que l'écran affichait. Si la commande a déjà avancé (double clic, deux écrans),
        on répond 409 au lieu de lui faire sauter une étape."""
        o = conn.execute("SELECT status FROM orders WHERE id = ? AND restaurant_id = ?",
                         (order_id, user["restaurant_id"])).fetchone()
        if not o or o["status"] not in KITCHEN_FLOW:
            raise HTTPException(400, "Commande inexistante ou non payée")
        if seen is not None and seen != o["status"]:
            raise HTTPException(409, "L'écran vient d'être mis à jour : cette commande a déjà avancé.")
        new = KITCHEN_FLOW[o["status"]]
        cur = conn.execute("UPDATE orders SET status=? WHERE id=? AND status=?", (new, order_id, o["status"]))
        conn.commit()
        if cur.rowcount != 1:
            raise HTTPException(409, "L'écran vient d'être mis à jour : cette commande a déjà avancé.")
        return {"order_id": order_id, "status": new}

    # --- Tableau de bord du patron -----------------------------------------
    @app.get("/api/dashboard")
    def dashboard(user: sqlite3.Row = Depends(require())):
        """Chiffres du jour (heure locale) de CE restaurant : uniquement les commandes payées."""
        rid = user["restaurant_id"]
        paid = f"restaurant_id = ? AND status != 'en_attente_paiement' AND {local_day} = {today}"
        tot = conn.execute(f"SELECT COALESCE(SUM(total),0) AS revenue, COUNT(*) AS orders "
                           f"FROM orders WHERE {paid}", (rid,)).fetchone()
        methods = conn.execute(f"SELECT payment_method, SUM(total) AS t FROM orders WHERE {paid} "
                               "GROUP BY payment_method", (rid,)).fetchall()
        top = conn.execute(
            "SELECT i.name, SUM(i.qty) AS qty, SUM(i.qty * i.price) AS amount "
            "FROM order_items i JOIN orders o ON o.id = i.order_id "
            "WHERE o.restaurant_id = ? AND o.status != 'en_attente_paiement' "
            f"AND {local_day_o} = {today} GROUP BY i.name ORDER BY qty DESC LIMIT 5", (rid,)).fetchall()
        pending = conn.execute("SELECT COUNT(*) FROM orders WHERE restaurant_id = ? "
                               "AND status='en_attente_paiement'", (rid,)).fetchone()[0]
        cashiers = conn.execute(
            "SELECT u.name, COUNT(*) AS orders, SUM(o.total) AS total FROM orders o "
            "JOIN users u ON u.id = o.cash_by WHERE o.restaurant_id = ? AND o.payment_method='cash' "
            f"AND {local_day_o} = {today} GROUP BY u.name ORDER BY u.name", (rid,)).fetchall()
        waiting = conn.execute(
            "SELECT o.card_number, o.total, o.cash_received_at, u.name AS cashier FROM orders o "
            "JOIN users u ON u.id = o.cash_received_by WHERE o.restaurant_id = ? AND o.status = 'en_attente_paiement' "
            "ORDER BY o.cash_received_at", (rid,)).fetchall()
        return {"awaiting_code": [dict(r) for r in waiting],   # espèces prises, mais le client n'a pas encore tapé son code
                "revenue": tot["revenue"], "orders": tot["orders"], "pending": pending,
                "cash_by_cashier": [dict(r) for r in cashiers],
                "by_method": {m["payment_method"]: m["t"] for m in methods},
                "top_items": [dict(r) for r in top]}

    # --- Historique (patron) ---------------------------------------------------
    def parse_day(text: str) -> date:
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise HTTPException(400, "Date invalide (format AAAA-MM-JJ)")

    PAID = "restaurant_id = ? AND status != 'en_attente_paiement'"

    @app.get("/api/history")
    def history(start: str, end: str, user: sqlite3.Row = Depends(require())):
        """Résumé jour par jour (jours avec ventes, du plus récent au plus ancien), sur 92 jours max."""
        d1, d2 = parse_day(start), parse_day(end)
        if d2 < d1 or (d2 - d1).days > 92:
            raise HTTPException(400, "Période invalide (92 jours maximum)")
        rid, a, b = user["restaurant_id"], d1.isoformat(), d2.isoformat()
        days = conn.execute(
            f"SELECT {local_day} AS day, COUNT(*) AS orders, SUM(total) AS revenue, "
            "SUM(CASE WHEN payment_method='cash' THEN total ELSE 0 END) AS cash, "
            "SUM(CASE WHEN payment_method='mobile_money' THEN total ELSE 0 END) AS mobile_money "
            f"FROM orders WHERE {PAID} AND {local_day} BETWEEN ? AND ? "
            "GROUP BY day ORDER BY day DESC", (rid, a, b)).fetchall()
        cashiers = conn.execute(
            f"SELECT {local_day_o} AS day, u.name, COUNT(*) AS orders, SUM(o.total) AS total "
            "FROM orders o JOIN users u ON u.id = o.cash_by "
            f"WHERE o.restaurant_id = ? AND o.payment_method='cash' AND {local_day_o} BETWEEN ? AND ? "
            "GROUP BY day, u.name ORDER BY u.name", (rid, a, b)).fetchall()
        top = conn.execute(
            "SELECT i.name, SUM(i.qty) AS qty, SUM(i.qty * i.price) AS amount "
            "FROM order_items i JOIN orders o ON o.id = i.order_id "
            f"WHERE o.restaurant_id = ? AND o.status != 'en_attente_paiement' AND {local_day_o} BETWEEN ? AND ? "
            "GROUP BY i.name ORDER BY qty DESC LIMIT 5", (rid, a, b)).fetchall()
        out = []
        for d in days:
            out.append({**dict(d), "cash_by_cashier": [
                {"name": c["name"], "orders": c["orders"], "total": c["total"]}
                for c in cashiers if c["day"] == d["day"]]})
        return {"days": out, "top_items": [dict(r) for r in top],
                "totals": {"orders": sum(d["orders"] for d in days),
                           "revenue": sum(d["revenue"] for d in days),
                           "cash": sum(d["cash"] for d in days),
                           "mobile_money": sum(d["mobile_money"] for d in days)}}

    @app.get("/api/history/orders")
    def history_orders(day: str, user: sqlite3.Row = Depends(require())):
        """Détail des commandes payées un jour donné (heure locale)."""
        d = parse_day(day).isoformat()
        rows = conn.execute(
            "SELECT o.id, o.card_number, o.total, o.status, o.payment_method, o.paid_at, u.name AS cashier "
            "FROM orders o LEFT JOIN users u ON u.id = o.cash_by "
            f"WHERE o.restaurant_id = ? AND o.status != 'en_attente_paiement' AND {local_day_o} = ? "
            "ORDER BY o.paid_at", (user["restaurant_id"], d)).fetchall()
        out = []
        for r in rows:
            lines = conn.execute("SELECT name, qty FROM order_items WHERE order_id = ?", (r["id"],)).fetchall()
            out.append({**dict(r), "lines": [dict(x) for x in lines]})
        return out

    # --- Plateforme (administrateur : toi) ---------------------------------
    @app.post("/api/admin/restaurants")
    def create_restaurant(body: RestaurantIn, _: sqlite3.Row = Depends(require_admin)):
        try:
            with tx():  # tout ou rien : restaurant, patron, cartes et menu d'exemple
                cur = conn.execute("INSERT INTO restaurants(slug, name, paid_until) VALUES (?, ?, ?)",
                                   (body.slug, body.name, (today_local() + timedelta(days=trial_days)).isoformat()))
                rid = cur.lastrowid
                ucur = conn.execute("INSERT INTO users(restaurant_id, name, role, pw_salt, pw_hash) VALUES (?,?,'patron',?,?)",
                                    (rid, body.patron_name, "", ""))
                pw = issue_temp_password(ucur.lastrowid, body.patron_name, "patron")   # le propriétaire ne choisit PAS ce mot de passe
                add_cards(rid, body.cards)
                if body.demo_menu:
                    conn.executemany("INSERT INTO menu_items(restaurant_id, name, price) VALUES (?,?,?)",
                                     [(rid, n, p) for n, p in DEMO_MENU])
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Cette adresse (slug) est déjà prise")
        return {"id": rid, "slug": body.slug, "url": f"/r/{body.slug}/patron",
                "patron": body.patron_name, "temporary_password": pw, "expires_in_days": temp_days}

    @app.get("/api/admin/restaurants")
    def list_restaurants(_: sqlite3.Row = Depends(require_admin)):
        rows = conn.execute(
            "SELECT r.id, r.slug, r.name, r.active, r.created_at, "
            "(SELECT COUNT(*) FROM users u WHERE u.restaurant_id = r.id AND u.active = 1 AND u.deleted_at IS NULL) AS users, "
            "(SELECT COUNT(*) FROM orders o WHERE o.restaurant_id = r.id AND o.status != 'en_attente_paiement') AS paid_orders "
            "FROM restaurants r ORDER BY r.created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def set_restaurant_active(rid: int, active: int):
        cur = conn.execute("UPDATE restaurants SET active = ? WHERE id = ?", (active, rid))
        if cur.rowcount == 0:
            raise HTTPException(404, "Restaurant introuvable")
        conn.commit()
        return {"ok": True}

    @app.post("/api/admin/restaurants/{rid}/suspend")
    def suspend_restaurant(rid: int, _: sqlite3.Row = Depends(require_admin)):
        return set_restaurant_active(rid, 0)

    @app.post("/api/admin/restaurants/{rid}/activate")
    def activate_restaurant(rid: int, _: sqlite3.Row = Depends(require_admin)):
        return set_restaurant_active(rid, 1)

    # --- Page du propriétaire : vue d'ensemble, détail, abonnement, comptes admin ----------------
    # Règle : l'administrateur voit l'ACTIVITÉ d'un restaurant (nombres, dates), jamais ses commandes ni ses montants.
    RESTAURANT_ROWS = (
        "SELECT r.id, r.slug, r.name, r.active, r.created_at, r.paid_until, r.on_trial, r.plan, r.service_mode, "
        "r.logo IS NOT NULL AS has_logo, "
        "(SELECT COUNT(*) FROM users u WHERE u.restaurant_id = r.id AND u.active = 1) AS users, "
        "(SELECT MAX(o.paid_at) FROM orders o WHERE o.restaurant_id = r.id AND o.paid_at IS NOT NULL) AS last_order_at, "
        "(SELECT COUNT(*) FROM orders o WHERE o.restaurant_id = r.id AND o.paid_at IS NOT NULL "
        " AND o.paid_at > datetime('now', '-30 days')) AS orders_30d "
        "FROM restaurants r")

    def restaurant_row(r) -> dict:
        d = dict(r)
        d["active"], d["has_logo"] = bool(d["active"]), bool(d["has_logo"])
        d["subscription"] = subscription(r)
        for k in ("paid_until", "on_trial", "plan"):
            d.pop(k)
        return d

    @app.get("/api/admin/overview")
    def admin_overview(_: sqlite3.Row = Depends(require_admin)):
        rows = [restaurant_row(r) for r in conn.execute(RESTAURANT_ROWS).fetchall()]
        urgency = {"expire": 0, "bientot": 1}            # à traiter en premier : expirés, puis bientôt expirés
        rows.sort(key=lambda r: r["created_at"], reverse=True)
        rows.sort(key=lambda r: urgency.get(r["subscription"]["status"], 2))   # tri stable : les plus récents d'abord ensuite
        count = lambda st: sum(1 for r in rows if r["subscription"]["status"] == st)
        paid = "paid_at IS NOT NULL AND paid_at > datetime('now', ?)"
        return {
            "restaurants": {"total": len(rows), "active": sum(r["active"] for r in rows),
                            "suspended": sum(not r["active"] for r in rows),
                            "without_orders": sum(r["last_order_at"] is None for r in rows)},
            "orders": {"last_7_days": conn.execute(f"SELECT COUNT(*) FROM orders WHERE {paid}", ("-7 days",)).fetchone()[0],
                       "last_30_days": conn.execute(f"SELECT COUNT(*) FROM orders WHERE {paid}", ("-30 days",)).fetchone()[0]},
            "subscriptions": {"trial": count("essai"), "active": count("actif"), "expiring_soon": count("bientot"),
                              "expired": count("expire"), "none": count("aucun")},
            "restaurants_list": rows}

    @app.get("/api/admin/restaurants/{rid}")
    def admin_restaurant(rid: int, _: sqlite3.Row = Depends(require_admin)):
        r = conn.execute(RESTAURANT_ROWS + " WHERE r.id = ?", (rid,)).fetchone()
        if not r:
            raise HTTPException(404, "Restaurant introuvable")
        out = restaurant_row(r)
        out["patrons"] = [{"id": x["id"], "name": x["name"], "active": x["active"], **account_state(x)} for x in conn.execute(
            "SELECT id, name, active, must_change_password, temp_expires_at, last_login_at FROM users "
            "WHERE restaurant_id = ? AND role = 'patron' AND deleted_at IS NULL ORDER BY name", (rid,))]
        out["team"] = {x["role"]: x["n"] for x in conn.execute(
            "SELECT role, COUNT(*) AS n FROM users WHERE restaurant_id = ? AND active = 1 AND deleted_at IS NULL GROUP BY role", (rid,))}
        out["cards"] = conn.execute("SELECT COUNT(*) FROM cards WHERE restaurant_id = ?", (rid,)).fetchone()[0]
        out["menu_items"] = conn.execute("SELECT COUNT(*) FROM menu_items WHERE restaurant_id = ?", (rid,)).fetchone()[0]
        return out

    @app.post("/api/admin/restaurants/{rid}/subscription")
    def admin_subscription(rid: int, body: SubscriptionIn, _: sqlite3.Row = Depends(require_admin)):
        """Enregistre un paiement : « payé jusqu'au… » (date précise) ou « prolonger de N jours »."""
        r = conn.execute("SELECT paid_until FROM restaurants WHERE id = ?", (rid,)).fetchone()
        if not r:
            raise HTTPException(404, "Restaurant introuvable")
        today = today_local()
        if body.paid_until:
            try:
                until = date.fromisoformat(body.paid_until)
            except ValueError:
                raise HTTPException(400, "Date invalide (format AAAA-MM-JJ)")
            if not today - timedelta(days=365) <= until <= today + timedelta(days=800):
                raise HTTPException(400, "Date trop éloignée")
        elif body.extend_days:
            current = date.fromisoformat(r["paid_until"]) if r["paid_until"] else today
            until = max(current, today) + timedelta(days=body.extend_days)   # on prolonge à partir de la fin, ou d'aujourd'hui si expiré
        else:
            raise HTTPException(400, "Indiquez une date (paid_until) ou un nombre de jours (extend_days)")
        with tx():
            conn.execute("UPDATE restaurants SET paid_until = ?, on_trial = 0 WHERE id = ?", (until.isoformat(), rid))
        return admin_restaurant(rid, _)

    @app.post("/api/admin/users/{user_id}/reset-password")
    def admin_reset_patron_password(user_id: int, _: sqlite3.Row = Depends(require_admin)):
        """Un patron a oublié son mot de passe : le système en génère un NOUVEAU provisoire (renvoyé une seule fois),
        que le patron devra remplacer. Le propriétaire ne connaît donc jamais le vrai mot de passe d'un patron.
        Seul celui d'un PATRON : un caissier ou la cuisine, c'est au patron de s'en occuper."""
        u = conn.execute("SELECT id, name FROM users WHERE id = ? AND role = 'patron' AND restaurant_id IS NOT NULL", (user_id,)).fetchone()
        if not u:
            raise HTTPException(404, "Patron introuvable")
        with tx():
            pw = issue_temp_password(user_id, u["name"], "patron")
        return {"temporary_password": pw, "expires_in_days": temp_days}

    @app.delete("/api/admin/users/{user_id}")
    def admin_delete_patron(user_id: int, me_: sqlite3.Row = Depends(require_admin)):
        """Supprime le compte d'un PATRON (définitif). Les comptes de son équipe sont l'affaire du patron."""
        u = conn.execute("SELECT id, name FROM users WHERE id = ? AND role = 'patron' AND restaurant_id IS NOT NULL "
                         "AND deleted_at IS NULL", (user_id,)).fetchone()
        if not u:
            raise HTTPException(404, "Patron introuvable")
        with tx():
            kept = delete_account(user_id)
        security_log.info("patron supprimé : %s par %s", u["name"], me_["name"])
        return {"ok": True, "history_kept": kept}

    @app.delete("/api/admin/admins/{user_id}")
    def admin_delete_admin(user_id: int, me_: sqlite3.Row = Depends(require_admin)):
        if user_id == me_["id"]:
            raise HTTPException(400, "Vous ne pouvez pas supprimer votre propre compte")
        u = conn.execute("SELECT id, name FROM users WHERE id = ? AND restaurant_id IS NULL AND deleted_at IS NULL", (user_id,)).fetchone()
        if not u:
            raise HTTPException(404, "Administrateur introuvable")
        with tx():
            kept = delete_account(user_id)
        security_log.info("administrateur supprimé : %s par %s", u["name"], me_["name"])
        return {"ok": True, "history_kept": kept}

    @app.post("/api/admin/restaurants/{rid}/delete")
    def admin_delete_restaurant(rid: int, body: DeleteRestaurantIn, me_: sqlite3.Row = Depends(require_admin)):
        """Supprime un restaurant et TOUTES ses données (commandes, équipe, menu, cartes, réglages). IRRÉVERSIBLE.
        Garde-fous : le restaurant doit être suspendu, son adresse doit être retapée, aucun paiement en ligne ne doit
        rester à régler, et une copie de sécurité de toute la base est faite juste avant."""
        r = conn.execute("SELECT id, slug, active FROM restaurants WHERE id = ?", (rid,)).fetchone()
        if not r:
            raise HTTPException(404, "Restaurant introuvable")
        if body.confirm != r["slug"]:
            raise HTTPException(400, f"Pour confirmer, tapez exactement l'adresse du restaurant : {r['slug']}")
        if r["active"]:
            raise HTTPException(400, "Suspendez d'abord ce restaurant : sa suppression est définitive.")
        if conn.execute(f"SELECT 1 FROM payments WHERE restaurant_id = ? AND (status = 'paid_orphan' OR ({LIVE_PAYMENT_SQL})) LIMIT 1",
                        (rid, f"-{RESERVATION_SECONDS} seconds")).fetchone():
            raise HTTPException(400, "Des paiements en ligne sont en cours ou à rembourser : réglez-les avant de supprimer ce restaurant.")
        backup = safety_copy(conn, f"suppression-{r['slug']}")   # de quoi revenir en arrière en cas d'erreur
        with tx():
            for sql in (
                "DELETE FROM payments WHERE restaurant_id = ?",
                "DELETE FROM order_items WHERE order_id IN (SELECT id FROM orders WHERE restaurant_id = ?)",
                "DELETE FROM orders WHERE restaurant_id = ?",
                "DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE restaurant_id = ?)",
                "DELETE FROM users WHERE restaurant_id = ?",
                "DELETE FROM cards WHERE restaurant_id = ?",
                "DELETE FROM menu_items WHERE restaurant_id = ?",
                "DELETE FROM categories WHERE restaurant_id = ?",
                "DELETE FROM payment_settings WHERE restaurant_id = ?",
                "DELETE FROM restaurants WHERE id = ?",
            ):
                conn.execute(sql, (rid,))
        security_log.warning("RESTAURANT SUPPRIMÉ : %s par %s (copie de sécurité : %s)", r["slug"], me_["name"], backup)
        return {"ok": True, "backup": backup.rsplit("/", 1)[-1] if backup else None}

    @app.post("/api/admin/restaurants/{rid}/patrons")
    def admin_add_patron(rid: int, body: AdminIn, _: sqlite3.Row = Depends(require_admin)):   # AdminIn : le nom seulement, le rôle est toujours « patron »
        """Ajoute un patron (par exemple quand il n'en reste aucun d'actif). Mot de passe provisoire généré."""
        if not conn.execute("SELECT 1 FROM restaurants WHERE id = ?", (rid,)).fetchone():
            raise HTTPException(404, "Restaurant introuvable")
        try:
            with tx():
                cur = conn.execute("INSERT INTO users(restaurant_id, name, role, pw_salt, pw_hash) VALUES (?,?,'patron',?,?)",
                                   (rid, body.name, "", ""))
                pw = issue_temp_password(cur.lastrowid, body.name, "patron")
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Ce nom existe déjà dans ce restaurant")
        return {"id": cur.lastrowid, "name": body.name, "role": "patron", "temporary_password": pw, "expires_in_days": temp_days}

    @app.get("/api/admin/admins")
    def admin_list_admins(_: sqlite3.Row = Depends(require_admin)):
        return [{"id": r["id"], "name": r["name"], "active": r["active"], **account_state(r)} for r in conn.execute(
            "SELECT id, name, active, must_change_password, temp_expires_at, last_login_at FROM users WHERE restaurant_id IS NULL AND deleted_at IS NULL ORDER BY name")]

    @app.post("/api/admin/admins")
    def admin_add_admin(body: AdminIn, _: sqlite3.Row = Depends(require_admin)):
        """Ajoute un administrateur de la plateforme. Mot de passe provisoire généré, à changer à la première connexion."""
        try:
            with tx():
                cur = conn.execute("INSERT INTO users(restaurant_id, name, role, pw_salt, pw_hash) VALUES (NULL,?,'admin',?,?)",
                                   (body.name, "", ""))
                pw = issue_temp_password(cur.lastrowid, body.name, "admin")
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Ce nom existe déjà")
        return {"id": cur.lastrowid, "name": body.name, "temporary_password": pw, "expires_in_days": temp_days}

    def set_admin_active(user_id: int, active: int, me_: sqlite3.Row):
        if not conn.execute("SELECT 1 FROM users WHERE id = ? AND restaurant_id IS NULL AND deleted_at IS NULL", (user_id,)).fetchone():
            raise HTTPException(404, "Administrateur introuvable")
        if user_id == me_["id"] and not active:
            raise HTTPException(400, "Vous ne pouvez pas désactiver votre propre compte")
        with tx():
            conn.execute("UPDATE users SET active = ? WHERE id = ?", (active, user_id))
            if not active:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        return {"ok": True}

    @app.post("/api/admin/admins/{user_id}/deactivate")
    def admin_deactivate(user_id: int, me_: sqlite3.Row = Depends(require_admin)):
        return set_admin_active(user_id, 0, me_)

    @app.post("/api/admin/admins/{user_id}/reactivate")
    def admin_reactivate(user_id: int, me_: sqlite3.Row = Depends(require_admin)):
        return set_admin_active(user_id, 1, me_)

    @app.get("/healthz")
    def healthz():
        """Contrôle de santé pour l'hébergeur. Ne révèle rien de sensible."""
        try:
            conn.execute("SELECT 1").fetchone()
            return {"status": "ok", "version": __version__, "schema": schema_version(conn)}
        except Exception:
            security_log.exception("contrôle de santé : base inaccessible")
            return JSONResponse({"status": "erreur"}, status_code=503)

    # --- Pages web ------------------------------------------------------------
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/r/{slug}/{page}", include_in_schema=False)
    def staff_page(slug: str, page: str):
        if page not in PAGES:
            raise HTTPException(404)
        return FileResponse(STATIC / f"{page}.html")

    @app.get("/admin", include_in_schema=False)
    def admin_page():
        return FileResponse(STATIC / "admin.html")

    return app


app = create_app() if os.getenv("WINNERQR_AUTOSTART", "1") == "1" else None
