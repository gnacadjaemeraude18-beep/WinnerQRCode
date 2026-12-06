# WinnerQRCode

**SaaS de commande par QR code pour restaurants**, pensé pour le Bénin.
Le client commande et paie depuis son téléphone ; la cuisine ne reçoit **que les commandes payées**.

Chaque restaurant est un espace isolé : son menu, ses cartes QR, son équipe, ses chiffres. Une seule installation sert tous les restaurants clients.

## L'idée en cinq points

1. **Cartes QR dans une boîte.** À l'entrée, une boîte contient des cartes numérotées, chacune avec son QR code. Le client en prend une, s'assoit et la scanne. Carte dans la boîte = libre, sur une table = occupée : la boîte fait foi, le logiciel ne suit pas l'état des cartes.
2. **Le client choisit son moyen de paiement** en commandant : **espèces** ou **Mobile Money**.
3. **Pas de paiement, pas de cuisine.** Une commande reste invisible en cuisine tant qu'elle n'est pas payée.
4. **Espèces : un code d'encaissement.** Le caissier prend l'argent et appuie sur « Encaisser » ; un code de 4 caractères s'affiche, qu'il donne au client. Le client le tape sur son téléphone : c'est cette saisie qui envoie la commande en cuisine, et c'est à ce moment seulement que l'encaissement est crédité au caissier.
5. **Plusieurs restaurants, plusieurs caissiers.** Les données de chaque restaurant sont isolées (des tests le vérifient). Chaque caissier a son compte, et chaque encaissement porte son nom.
6. **Chaque restaurant a son image, sans effort.** Le patron ajoute son **logo** : la **couleur de l'écran du client en est déduite automatiquement** (modifiable en un clic). Les contrastes, les boutons et le thème sombre s'ajustent tout seuls pour rester lisibles, quelle que soit la couleur. Le menu a des **catégories, des photos et des descriptions**, et un **mode de service** (à table ou au comptoir) adapte les messages au restaurant ou au fast food.

## Parcours d'une commande en espèces

```mermaid
sequenceDiagram
    participant C as Client (téléphone)
    participant A as API
    participant K as Caissier
    participant U as Cuisine
    C->>A: scanne sa carte, commande (paiement : espèces)
    A-->>C: commande « en attente de paiement » (invisible en cuisine)
    C->>K: donne les espèces
    K->>A: « Encaisser » (son nom est enregistré)
    A-->>K: code à 4 caractères
    K->>C: donne le code
    C->>A: tape le code
    A->>U: commande payée : elle apparaît en cuisine
    Note over A: l'encaissement est crédité au caissier à cet instant
```

**Mobile Money** : le client est envoyé sur la page de paiement du service de son restaurant (FedaPay), paie avec son téléphone, et revient sur sa commande. Le serveur **vérifie lui-même** auprès du service que la transaction est payée, pour le bon montant, avant de la passer en `payée`. La caisse n'est jamais concernée. L'argent va **directement sur le compte du restaurant**.

Statuts d'une commande : `en_attente_paiement` → `payee` → `en_preparation` → `prete` → `servie`.

## Qui fait quoi

| Compte | Page | Rôle |
|---|---|---|
| **Administrateur** (la plateforme) | `/admin` | Vue d'ensemble, suivi des abonnements, réinitialisation du mot de passe d'un patron, gestion des administrateurs, création et suspension de restaurants. Voit l'**activité** des restaurants, jamais leurs commandes ni leur argent. |
| **Patron** | `/r/<restaurant>/patron` | Tableau de bord du jour (chiffre, espèces / Mobile Money, plats les plus vendus, **espèces par caissier**), `historique` par période, **`restaurant`** (logo, nom, couleur, mode de service, aperçu de l'écran client), **`paiement`** (relier son compte de paiement), `menu` (catégories, descriptions, photos), `cartes` QR à imprimer, `comptes` de l'équipe (créer, réinitialiser un mot de passe, désactiver, supprimer). Peut dépanner à la caisse et en cuisine. |
| **Caissier** (plusieurs possibles) | `/r/<restaurant>/caisse` | Voit **seulement** les clients qui paient en espèces. Encaisse, donne le code, peut annuler un clic par erreur (lui ou le patron) tant que le client n'a pas tapé son code. |
| **Cuisine** | `/r/<restaurant>/cuisine` | Voit les commandes payées, les fait avancer : commencer, prête, servie. |
| **Client** (sans compte) | `/c/<jeton>` (le QR de sa carte) | Voit le menu aux couleurs du restaurant (logo, catégories, photos), commande, choisit son paiement, tape son code, suit sa commande. Rien à installer, aucun compte. |

Un restaurant suspendu perd aussitôt son personnel connecté et ne peut plus recevoir de commandes, sans toucher aux autres.

## Démarrer

```bash
pip install -r requirements.txt            # pour lancer aussi les tests : pip install -r requirements-dev.txt
python -m tools.create_admin TON-NOM            # le compte plateforme, une seule fois
BASE_URL=https://ton-domaine uvicorn app.main:app --host 0.0.0.0 --port 8000
pytest                                           # toute la suite de tests
```

1. Ouvrir `/admin`, se connecter, **créer un restaurant** (nom, adresse, patron, nombre de cartes).
2. Le patron ouvre `/r/<adresse>/patron`, ajoute son **menu**, imprime ses **cartes QR** et crée son **équipe**.
3. Chaque employé se connecte sur la page de son rôle avec son nom et son mot de passe.

### Configuration

| Variable | Rôle | Défaut |
|---|---|---|
| `DB_PATH` | Fichier de la base SQLite | `winnerqr.db` |
| `BASE_URL` | Adresse publique inscrite dans les QR codes | adresse de la requête |
| `PAYMENT_SECRET` | Secret de signature du webhook de paiement | `dev-payment-secret` (**à changer**) |
| `TZ_OFFSET_HOURS` | Décalage horaire pour « le jour » (Bénin = UTC+1) | `1` |
| `ENV` | `dev` active le paiement simulé ; **mettre `prod` en production** (cookies sécurisés, HSTS, API masquée). Refus de démarrer si `ENV=dev` et `BASE_URL` en https | `dev` |
| `SECRETS_KEY` | Chiffre les clés de paiement des restaurants (`python -m tools.make_secrets_key`) ; **obligatoire en `prod`** | — |
| `MOBILE_MONEY_ENABLED` | Interrupteur général du paiement en ligne : `1` seulement une fois FedaPay validé en sandbox | `1` en `dev`, `0` sinon |
| `TRIAL_DAYS` | Essai offert à un nouveau restaurant | `30` |
| `TEMP_PASSWORD_DAYS` | Validité d'un mot de passe provisoire non encore remplacé | `7` |
| `STALE_HOURS` | Délai après lequel une commande jamais payée et jamais encaissée disparaît | `6` |

## Sécurité en bref

- Le restaurant est toujours déduit de la **session** du personnel ou de la **carte scannée**, jamais d'un identifiant envoyé par le navigateur.
- **Personne ne connaît le mot de passe de quelqu'un d'autre.** Un compte créé ou réinitialisé reçoit un mot de passe **provisoire généré par le système** (nom + poste + 8 caractères au hasard, par exemple `Awa-Caissier-K7P2-M9XQ`), affiché une seule fois à celui qui le transmet. À sa **première connexion**, la personne doit choisir le sien : tant qu'elle ne l'a pas fait, rien d'autre ne fonctionne. Le provisoire expire au bout de 7 jours, et d'une heure une fois utilisé pour se connecter. **Chacun peut changer son mot de passe à tout moment** (lien « Changer mon mot de passe » sur toutes les pages).
- Mots de passe hachés (scrypt), 8 caractères minimum, mots de passe courants refusés, session de 12 h, blocage 5 minutes après 5 échecs.
- **Suppression** : un patron peut supprimer un compte de son équipe, et le propriétaire un patron, un administrateur ou un restaurant entier (suspension préalable, adresse retapée, copie de sécurité faite avant, refusé s'il reste un paiement à rembourser). Le nom d'un caissier qui a encaissé reste dans l'historique sous la forme « awa (supprimé) ».
- Les prix sont calculés côté serveur. Le serveur vérifie lui-même chaque paiement en ligne auprès du service de paiement.
- Un code d'encaissement est unique parmi les commandes en attente, ne marche que pour sa commande et le téléphone du client qui l'a passée, et se bloque après 5 essais faux.
- Les mauvais mots de passe bloquent **l'adresse** de celui qui se trompe (5 essais par compte), pas le vrai propriétaire qui se connecte d'ailleurs ; un compte visé depuis beaucoup d'adresses est freiné à 20 échecs en 10 minutes.
- Aucune route ne modifie le montant, le statut ou le caissier d'une commande déjà enregistrée.

## État du projet

**Fait et testé** : page du propriétaire, sécurité renforcée, paiement en ligne prêt à brancher, migrations, sauvegardes, identité du restaurant (logo, couleur automatique, mode de service), menu avec catégories et photos, écran du client, multi-restaurants isolés, administration de la plateforme, cartes QR et leur impression, menu, choix du paiement par le client, parcours espèces avec code et annulation, plusieurs caissiers sans double encaissement, cuisine, tableau de bord, historique, comptes et rôles.

**Reste à faire**
- [ ] **Valider FedaPay en sandbox** (guide : `docs/deploiement.md`, section 9). Le code est prêt, mais n'a jamais parlé au vrai service.
- [ ] **Première installation d'essai** sur un serveur (Docker non testé ici), puis essai sur de vrais téléphones.
- [ ] Facturation automatique des abonnements (aujourd'hui suivis à la main depuis `/admin`).
- [ ] Double authentification pour les patrons et le propriétaire ; audit de sécurité par un tiers avant de manipuler beaucoup d'argent.

## Pour aller plus loin

- [`docs/architecture.md`](docs/architecture.md) : données, isolation, liste complète des routes, décisions de conception, limites connues.
- [`docs/securite.md`](docs/securite.md) : menaces, protections (toutes testées), et ce qui reste à votre charge.
- [`docs/deploiement.md`](docs/deploiement.md) : mise en ligne, sauvegardes, mises à jour, surveillance, **validation de FedaPay**, incidents, liste de contrôle.
- [`docs/interface.md`](docs/interface.md) : design de l'interface (le ticket, la couleur du restaurant), composants communs, règles à garder.
- [`docs/agents.md`](docs/agents.md) : les quatre agents de travail (testeur, relecteur, sécurité, développeur) et la commande `/revue`.

## Structure du dépôt

```
app/
  main.py        API, règles métier, isolation par restaurant
  db.py          schéma SQLite (une connexion par thread)
  auth.py        mots de passe et jetons de session
  images.py      logos et photos : relus, redimensionnés, ré-encodés ; couleur du logo
  theme.py       thème clair et sombre déduit d'une couleur, contrastes garantis
  payments.py    module de paiement interchangeable (FedaPay) : vérification auprès du service
  secrets_box.py chiffrement des clés de paiement
  static/        écran du client et pages du personnel (HTML + JavaScript, sans dépendance)
tools/
  create_admin.py        crée le compte administrateur de la plateforme
  backup.py              sauvegarde cohérente avec rotation
  make_secrets_key.py    génère la clé de chiffrement
  rotate_secrets_key.py  change la clé de chiffrement
tests/
  test_flow.py      parcours, rôles, isolation, sécurité, paiement, migrations, sauvegardes, côté client
  test_agents.py    cohérence des agents de travail et de la commande /revue
  test_revue.py     tests de la revue : verrouillage des comptes, compteurs, concurrence, limites des corps, migration 4, écrans (Node)
docs/
  architecture.md   documentation technique
  securite.md       menaces et protections
  deploiement.md    mise en ligne, sauvegardes, validation du paiement
Dockerfile, docker-compose.yml, Caddyfile, .env.example   déploiement (Docker non testé ici)
```
