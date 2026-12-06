# WinnerQRCode : contexte et règles pour le travail assisté

SaaS de commande par QR code pour restaurants (Bénin). Le client commande et paie depuis son téléphone ; la cuisine ne reçoit
que les commandes **payées**. Plusieurs restaurants par installation, chacun isolé. Lire `README.md`, puis `docs/architecture.md`
(données, isolation, routes) et `docs/securite.md` (menaces et protections).

## Commandes

- Installer : `pip install -r requirements-dev.txt`
- Tests : `python -m pytest -q` (environ une minute). **Toujours les lancer en entier avant de conclure.**
- Lancer en local : `uvicorn app.main:app --port 8000` (`ENV` vaut `dev` par défaut ; `ENV=prod` exige `SECRETS_KEY`).
- Analyse : `ruff check app tools --select F,B,E9,PLE --ignore E501,B008`

## Structure

- `app/main.py` : toute l'application (`create_app()`), routes, middleware de protection. `app/db.py` : schéma, migrations,
  copies de sécurité. `app/auth.py`, `app/payments.py`, `app/secrets_box.py`, `app/images.py`, `app/theme.py`.
- `app/static/` : pages du personnel et de l'écran client (JavaScript simple, sans outil de compilation).
- `tests/test_flow.py` : la suite de tests. `tools/` : administrateur, sauvegarde, clés. `docs/` : documentation.

## Invariants à ne jamais casser

1. **Isolation** : le restaurant est déduit de la session du personnel ou de la carte scannée, jamais d'une valeur envoyée par le navigateur.
2. **Pas de paiement, pas de cuisine** : une commande n'entre en cuisine qu'après paiement vérifié. La notification du service de paiement n'est qu'un déclencheur ; le serveur vérifie montant et devise, et règle une seule fois.
3. **Droits par rôle** : chaque route sensible est protégée par `require(...)` ou `require_admin`.
4. **Mots de passe** : jamais choisis par un autre. Le système génère un provisoire à remplacer à la première connexion.
5. **Aucune requête SQL construite avec une donnée** ; aucune donnée affichée autrement que par `textContent` ; aucun script en ligne.
6. **Structure de la base** : modifiée seulement par une **nouvelle** entrée de `MIGRATIONS` (`app/db.py`), avec un test.
7. **Aucun secret dans git, les journaux ou les messages d'erreur.**

## Style

- Tout texte visible par l'utilisateur est en **français simple** : phrases courtes, verbes d'action constants, erreurs qui disent quoi faire.
- Commentaires et messages de commit en français, au présent, qui disent le pourquoi.
- Ne jamais supprimer, affaiblir ou désactiver un test pour obtenir du vert.

## Git

- **Aucune mention d'auteur ou de co-auteur dans les commits** : pas de ligne `Co-Authored-By`, pas de signature d'outil.
  Garder l'identité déjà utilisée par le dépôt (`git log -1 --format='%an <%ae>'`).
- Ne pas pousser, créer de branche ni ouvrir de pull request sans demande explicite.

## Les quatre agents

`testeur`, `relecteur`, `securite`, `developpeur` (dossier `.claude/agents/`), enchaînés par la commande `/revue`.
Voir `docs/agents.md`.
