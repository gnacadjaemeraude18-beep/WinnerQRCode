"""Crée un compte du personnel.

Usage : python -m tools.create_user NOM ROLE [MOT_DE_PASSE]
ROLE : caissier | cuisine | patron   (sans mot de passe en argument, il est demandé)
"""
import getpass
import os
import sys

from app.auth import ROLES, hash_password
from app.db import connect, init_db


def main() -> None:
    if len(sys.argv) < 3 or sys.argv[2] not in ROLES:
        sys.exit(__doc__)
    name, role = sys.argv[1], sys.argv[2]
    password = sys.argv[3] if len(sys.argv) > 3 else getpass.getpass("Mot de passe : ")
    if len(password) < 6:
        sys.exit("Mot de passe trop court (6 caractères minimum)")
    conn = connect(os.getenv("DB_PATH", "winnerqr.db"))
    init_db(conn)
    salt, digest = hash_password(password)
    conn.execute("INSERT INTO users(name, role, pw_salt, pw_hash) VALUES (?,?,?,?)",
                 (name, role, salt, digest))
    conn.commit()
    print(f"Compte créé : {name} ({role})")


if __name__ == "__main__":
    main()
