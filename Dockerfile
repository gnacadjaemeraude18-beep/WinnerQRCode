# Image de production. Non testée dans l'environnement de développement (pas de Docker disponible) :
# à construire et à essayer une première fois sur le serveur avant d'y brancher de vrais restaurants.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    ENV=prod DB_PATH=/data/winnerqr.db

# Utilisateur sans droits : si l'application était compromise, elle ne pourrait presque rien faire du serveur.
RUN useradd --system --create-home --uid 10001 app && mkdir /data && chown app:app /data
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY tools ./tools
USER app
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

# UN SEUL processus : les freins anti-abus (essais de connexion, notifications) sont gardés en mémoire.
# --proxy-headers : on est derrière le serveur HTTPS (Caddy), qui transmet l'adresse réelle du visiteur.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
