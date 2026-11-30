"""Crée le compte administrateur de la plateforme (toi). Les restaurants se créent ensuite sur /admin.

Usage : python -m tools.create_admin NOM [MOT_DE_PASSE]
"""
import getpass
import os
import sys

from app.auth import hash_password
from app.db import connect, init_db


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    name = sys.argv[1]
    password = sys.argv[2] if len(sys.argv) > 2 else getpass.getpass("Mot de passe : ")
    if len(password) < 8:
        sys.exit("Mot de passe trop court (8 caractères minimum pour l'administrateur)")
    conn = connect(os.getenv("DB_PATH", "winnerqr.db"))
    init_db(conn)
    salt, digest = hash_password(password)
    conn.execute("INSERT INTO users(restaurant_id, name, role, pw_salt, pw_hash) VALUES (NULL,?, 'admin',?,?)",
                 (name, salt, digest))
    conn.commit()
    print(f"Administrateur créé : {name}")


if __name__ == "__main__":
    main()
