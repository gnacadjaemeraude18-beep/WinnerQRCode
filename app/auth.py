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


# --- Mot de passe provisoire ---------------------------------------------------------------------
# Lisible (le nom et le poste disent À QUI il est destiné quand on le transmet) mais SA SÉCURITÉ vient de la
# partie aléatoire : 8 caractères tirés au hasard (31^8, soit environ 850 milliards de combinaisons). C'est assez parce que
# l'essai est limité : compte bloqué après 5 échecs, adresse après 30, et mot de passe valable 7 jours seulement.
# Un mot de passe calculé seulement à partir du nom et du poste serait devinable par tous les collègues.
RANDOM_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # sans 0, O, 1, I, L : on le recopie à la main
ROLE_WORDS = {"patron": "Patron", "caissier": "Caissier", "cuisine": "Cuisine", "admin": "Admin"}


def temp_password(name: str, role: str) -> str:
    import unicodedata
    ascii_name = "".join(c for c in unicodedata.normalize("NFKD", name) if c.isalnum() and ord(c) < 128)[:12]
    who = (ascii_name[:1].upper() + ascii_name[1:].lower()) if ascii_name else "Compte"
    groups = ["".join(secrets.choice(RANDOM_ALPHABET) for _ in range(4)) for _ in range(2)]
    return "-".join([who, ROLE_WORDS.get(role, "Compte"), *groups])
