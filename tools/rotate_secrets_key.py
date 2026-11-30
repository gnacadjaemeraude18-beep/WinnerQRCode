"""Change la clé de chiffrement (SECRETS_KEY) : re-chiffre toutes les clés de paiement avec une nouvelle clé.

À faire si l'ancienne clé a pu fuiter, ou régulièrement par précaution.

    OLD_SECRETS_KEY=<ancienne> NEW_SECRETS_KEY=<nouvelle> python -m tools.rotate_secrets_key

Tout ou rien : si UNE clé ne peut pas être relue avec l'ancienne clé, rien n'est modifié.
Une copie de la base est faite avant (à côté, suffixe .avant-rotation). Ensuite : mettre la nouvelle clé dans .env,
redémarrer, puis détruire l'ancienne. Générer une nouvelle clé : python -m tools.make_secrets_key
"""
import os
import sqlite3
import sys

from app.secrets_box import SecretsBox


def rotate(db_path: str, old_key: str, new_key: str) -> int:
    old, new = SecretsBox(old_key), SecretsBox(new_key)
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute("SELECT restaurant_id, secret_enc FROM payment_settings").fetchall()
        recoded = [(new.encrypt(old.decrypt(blob)), rid) for rid, blob in rows]   # lève une erreur avant toute écriture
        conn.executemany("UPDATE payment_settings SET secret_enc = ?, updated_at = datetime('now') WHERE restaurant_id = ?", recoded)
        conn.commit()
        return len(recoded)
    finally:
        conn.close()


def main() -> None:
    db_path = os.getenv("DB_PATH", "winnerqr.db")
    old_key, new_key = os.getenv("OLD_SECRETS_KEY", ""), os.getenv("NEW_SECRETS_KEY", "")
    if not old_key or not new_key or old_key == new_key:
        sys.exit(__doc__)
    try:
        src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        dst = sqlite3.connect(db_path + ".avant-rotation")
        src.backup(dst); dst.execute("PRAGMA journal_mode = DELETE"); dst.close(); src.close()
        os.chmod(db_path + ".avant-rotation", 0o600)
        print(f"{rotate(db_path, old_key, new_key)} clé(s) de paiement re-chiffrée(s). Copie de sécurité : {db_path}.avant-rotation")
    except Exception as e:
        sys.exit(f"ÉCHEC, rien n'a été modifié : {e}")


if __name__ == "__main__":
    main()
