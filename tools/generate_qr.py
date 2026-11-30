"""Crée N cartes en base et génère un QR code PNG par carte.

Usage : python -m tools.generate_qr 20 https://mon-domaine.com
"""
import os
import secrets
import sys

import qrcode

from app.db import connect, init_db


def main(count: int, base_url: str, out_dir: str = "qr_out") -> None:
    conn = connect(os.getenv("DB_PATH", "winnerqr.db"))
    init_db(conn)
    os.makedirs(out_dir, exist_ok=True)
    for n in range(1, count + 1):
        row = conn.execute("SELECT token FROM cards WHERE number=?", (n,)).fetchone()
        token = row["token"] if row else secrets.token_urlsafe(24)  # 192 bits, non devinable
        if not row:
            conn.execute("INSERT INTO cards(number, token) VALUES (?, ?)", (n, token))
        qrcode.make(f"{base_url.rstrip('/')}/c/{token}").save(f"{out_dir}/carte_{n:02d}.png")
    conn.commit()
    print(f"{count} cartes prêtes dans {out_dir}/")


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])
