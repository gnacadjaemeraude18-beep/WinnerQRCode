"""Paiement en ligne : une interface commune, et un adaptateur par service (FedaPay aujourd'hui).

PRINCIPE DE SÉCURITÉ : on ne croit jamais ce que dit une notification (webhook) ou le navigateur du client.
Pour savoir si une commande est payée, le serveur INTERROGE le service de paiement lui-même, avec la clé
secrète du restaurant, et vérifie la transaction, le montant et la devise. Une notification n'est qu'un
déclencheur : un faux webhook ne peut rien faire d'autre que provoquer cette vérification.
"""
from dataclasses import dataclass
from typing import Protocol

import httpx

CURRENCY = "XOF"   # franc CFA : seule devise acceptée


class PaymentError(Exception):
    """Le service de paiement n'a pas répondu comme prévu (réseau, réponse inattendue)."""


class KeyRefused(PaymentError):
    """Le service dit clairement que la clé n'est pas acceptée (401 ou 403). Seul cas qui bloque une activation."""


@dataclass
class Charge:
    reference: str          # identifiant de la transaction chez le service de paiement
    pay_url: str | None     # page de paiement où envoyer le client


@dataclass
class Status:
    reference: str
    state: str              # "paid" | "failed" | "pending"
    amount: int
    currency: str           # vide si le service ne la précise pas
    detail: str = ""        # statut brut renvoyé par le service, pour comprendre un paiement qui reste « en attente »


class Provider(Protocol):
    name: str

    def create_charge(self, secret: str, *, amount: int, description: str, return_url: str) -> Charge: ...
    def fetch_status(self, secret: str, reference: str) -> Status: ...
    def check_key(self, secret: str) -> None: ...                    # lève PaymentError si la clé est refusée
    def reference_from_webhook(self, payload: dict) -> str | None: ...


class FedaPay:
    """Adaptateur FedaPay (https://docs.fedapay.com).

    ÉCRIT D'APRÈS LA DOCUMENTATION PUBLIQUE, À VALIDER EN SANDBOX avant d'ouvrir à de vrais clients :
    les adresses (création d'une transaction, lien de paiement) sont documentées ; la forme exacte des
    réponses est lue de façon tolérante, et les tests la simulent sans pouvoir appeler FedaPay.
    """
    name = "fedapay"
    BASES = {"sandbox": "https://sandbox-api.fedapay.com/v1", "live": "https://api.fedapay.com/v1"}
    PAID, FAILED = {"approved", "transferred"}, {"declined", "canceled", "cancelled", "refunded", "expired"}

    def __init__(self, mode: str = "sandbox", client: httpx.Client | None = None):
        self.base = self.BASES[mode]
        self.http = client or httpx.Client(timeout=8.0)

    def _call(self, method: str, path: str, secret: str, json: dict | None = None) -> dict:
        try:
            r = self.http.request(method, self.base + path, json=json,
                                  headers={"Authorization": f"Bearer {secret}", "Accept": "application/json"})
        except httpx.HTTPError:
            raise PaymentError("Le service de paiement ne répond pas")
        if r.status_code in (401, 403):
            raise KeyRefused("Clé refusée par le service de paiement")
        if r.status_code >= 400:
            raise PaymentError(f"Le service de paiement a refusé la demande ({r.status_code})")
        try:
            return r.json()
        except ValueError:
            raise PaymentError("Réponse illisible du service de paiement") from None

    @staticmethod
    def _tx(data: dict) -> dict:
        """FedaPay enveloppe l'objet sous une clé du type « v1/transaction » ; on accepte aussi l'objet nu."""
        for key in ("v1/transaction", "transaction"):
            if isinstance(data.get(key), dict):
                return data[key]
        return data

    @staticmethod
    def key_mode(secret: str) -> str | None:
        """FedaPay distingue deux comptes séparés : les clés de test commencent par sk_sandbox_, les réelles par sk_live_."""
        return "sandbox" if secret.startswith("sk_sandbox_") else "live" if secret.startswith("sk_live_") else None

    def create_charge(self, secret, *, amount, description, return_url):
        data = self._call("POST", "/transactions", secret, {
            "description": description[:200], "amount": amount, "currency": {"iso": CURRENCY}, "callback_url": return_url})
        tx = self._tx(data)
        if "id" not in tx:
            raise PaymentError("Transaction non créée")
        link = self._call("POST", f"/transactions/{tx['id']}/token", secret)
        url = link.get("url") or (self._tx(link).get("url") if isinstance(link, dict) else None)
        if not url:
            raise PaymentError("Lien de paiement manquant")
        return Charge(reference=str(tx["id"]), pay_url=url)

    def fetch_status(self, secret, reference):
        tx = self._tx(self._call("GET", f"/transactions/{reference}", secret))
        status = str(tx.get("status", "")).lower()
        cur = tx.get("currency")
        iso = (cur.get("iso") if isinstance(cur, dict) else cur) or tx.get("currency_iso") or ""
        try:
            amount = int(float(tx.get("amount", -1)))
        except (TypeError, ValueError):
            amount = -1
        state = "paid" if status in self.PAID else "failed" if status in self.FAILED else "pending"
        return Status(reference=str(tx.get("id", reference)), state=state, amount=amount,
                      currency=str(iso).upper(), detail=status or "(aucun statut dans la réponse)")

    def check_key(self, secret):
        """Une clé acceptée obtient une réponse 2xx sur une simple lecture. On essaie les deux adresses de liste
        possibles : « refusée » (401/403) est définitif ; toute autre réponse est « inconclusive », pas une preuve."""
        last = None
        for path in ("/transactions", "/transactions/search"):
            try:
                self._call("GET", path, secret)
                return
            except KeyRefused:
                raise
            except PaymentError as e:
                last = e
        raise last

    def reference_from_webhook(self, payload):
        for part in (payload.get("entity"), payload.get("data"), payload):
            if isinstance(part, dict) and part.get("id") is not None:
                return str(part["id"])
        return None


PROVIDERS = {"fedapay": FedaPay}
