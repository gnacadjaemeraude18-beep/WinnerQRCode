"""Affiche une nouvelle clé de chiffrement à mettre dans SECRETS_KEY (à garder dans un coffre, pas dans le dépôt)."""
from app.secrets_box import generate_key

if __name__ == "__main__":
    print(generate_key())
