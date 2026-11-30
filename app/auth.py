"""Mots de passe (scrypt) et jetons de session."""
import hashlib
import hmac
import secrets

ROLES = ("caissier", "cuisine", "patron")


def hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return salt.hex(), digest.hex()


def verify_password(password: str, salt_hex: str, hash_hex: str) -> bool:
    _, digest = hash_password(password, bytes.fromhex(salt_hex))
    return hmac.compare_digest(digest, hash_hex)


def new_token() -> tuple[str, str]:
    """(jeton envoyé au navigateur, empreinte stockée en base)."""
    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode()).hexdigest()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# Mots de passe les plus utilisés : refusés. (La longueur minimale, 8, est imposée par les modèles de l'API.)
COMMON_PASSWORDS = {
    "password", "password1", "motdepasse", "motdepasse1", "12345678", "123456789", "1234567890", "azerty123",
    "azertyuiop", "qwerty123", "qwertyuiop", "admin123", "administrateur", "11111111", "00000000", "abcd1234",
    "azerty1234", "bonjour123", "123123123", "iloveyou", "welcome1", "changeme", "changeme123",
}


def check_password(name: str, password: str) -> str | None:
    """Renvoie la raison du refus, ou None si le mot de passe est acceptable."""
    pw = password.strip().lower()
    if len(password) < 8:
        return "Mot de passe trop court (8 caractères minimum)"
    if pw == name.strip().lower():
        return "Le mot de passe ne doit pas être identique au nom"
    if pw in COMMON_PASSWORDS or len(set(pw)) <= 2:
        return "Mot de passe trop courant : choisissez-en un moins facile à deviner"
    return None
