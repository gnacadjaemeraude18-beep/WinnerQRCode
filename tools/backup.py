"""Sauvegarde cohérente de la base, avec rotation.

Usage : python -m tools.backup DOSSIER [--keep 14]

Utilise la sauvegarde intégrée de SQLite : la copie est cohérente même si l'application tourne et écrit.
Chaque copie est vérifiée (PRAGMA integrity_check) avant d'être gardée, puis les plus anciennes sont supprimées.
La copie contient les clés de paiement CHIFFRÉES : la clé SECRETS_KEY n'y est pas, gardez-la ailleurs.
"""
import argparse
import glob
import os
import sqlite3
import sys
import time


def backup(db_path: str, dest_dir: str, keep: int = 14) -> str:
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"Base introuvable : {db_path}")
    os.makedirs(dest_dir, mode=0o700, exist_ok=True)
    target = os.path.join(dest_dir, f"winnerqr-{time.strftime('%Y%m%d-%H%M%S')}.db")
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode = DELETE")   # un seul fichier autonome, sans fichiers annexes -wal / -shm
        verdict = dst.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        dst.close()
        src.close()
    if verdict != "ok":
        os.remove(target)
        raise RuntimeError(f"Sauvegarde corrompue, supprimée ({verdict})")
    os.chmod(target, 0o600)
    for old in sorted(glob.glob(os.path.join(dest_dir, "winnerqr-*.db")))[:-max(keep, 1)]:
        os.remove(old)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("dossier")
    parser.add_argument("--keep", type=int, default=14, help="nombre de sauvegardes à garder (défaut : 14)")
    parser.add_argument("--db", default=os.getenv("DB_PATH", "winnerqr.db"))
    args = parser.parse_args()
    try:
        print("Sauvegarde créée :", backup(args.db, args.dossier, args.keep))
    except Exception as e:
        sys.exit(f"ÉCHEC de la sauvegarde : {e}")


if __name__ == "__main__":
    main()
