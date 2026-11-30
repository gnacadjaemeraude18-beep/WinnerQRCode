"""Chiffrement des secrets enregistrés en base (clés de paiement des restaurants).

La clé de chiffrement n'est JAMAIS dans la base : elle vient de l'environnement (SECRETS_KEY).
Quelqu'un qui obtiendrait une copie de la base ne pourrait donc pas lire les clés de paiement.
Générer une clé : python -m tools.make_secrets_key"""
from cryptography.fernet import Fernet, InvalidToken


def generate_key() -> str:
    return Fernet.generate_key().decode()


class SecretsBox:
    def __init__(self, key: str):
        try:
            self._f = Fernet(key.encode())
        except Exception as e:  # clé mal formée
            raise ValueError("SECRETS_KEY invalide : générez-en une avec  python -m tools.make_secrets_key") from e

    def encrypt(self, text: str) -> bytes:
        return self._f.encrypt(text.encode())

    def decrypt(self, blob: bytes) -> str:
        try:
            return self._f.decrypt(bytes(blob)).decode()
        except InvalidToken as e:
            raise ValueError("Secret illisible : la clé SECRETS_KEY a changé depuis l'enregistrement") from e
