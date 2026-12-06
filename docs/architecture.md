# Architecture technique

## Vue d'ensemble

Une seule application **FastAPI** (Python) et une base **SQLite** servent tous les restaurants. Les pages du personnel sont du HTML et du JavaScript simples, servis par la même application, sans outil de build.

```
Téléphone du client ──┐
Page /caisse ─────────┤
Page /cuisine ────────┼──▶  API FastAPI  ──▶  SQLite (restaurants, cartes, menu,
Page /patron … ───────┤        │                      commandes, comptes, sessions)
Page /admin ──────────┘        ▲
                               │ webhook signé (HMAC)
                         Opérateur Mobile Money
```

## Isolation entre restaurants

Chaque donnée porte un `restaurant_id` (cartes, menu, commandes, comptes). Règle d'or : **le restaurant n'est jamais fourni par le navigateur**.

- Personnel : il vient de la **session** (cookie) → compte → restaurant.
- Client : il vient de la **carte scannée** (jeton secret) → restaurant.
- Toute requête qui touche une donnée précise (une commande, un compte, un plat) filtre aussi par ce restaurant. Un identifiant d'un autre restaurant donne « introuvable ».
- L'administrateur de la plateforme n'a **pas** de restaurant : il n'accède à aucune donnée de restaurant.
- Un restaurant suspendu coupe ses sessions et bloque le scan de ses cartes.

Des tests essaient de franchir la frontière : encaisser, avancer, lire, modifier ou désactiver quelque chose d'un autre restaurant.

## Données

| Table | Contenu |
|---|---|
| `restaurants` | adresse (`slug`), nom, actif ou suspendu, **identité** : logo (PNG nettoyé), couleur du logo, couleur choisie (vide = automatique), mode de service (`table` ou `comptoir`) |
| `users` | compte (`admin`, `patron`, `caissier`, `cuisine`), mot de passe haché, rattaché à un restaurant (sauf `admin`) |
| `sessions` | jetons de session (seule l'empreinte est stockée) |
| `cards` | numéro et jeton secret du QR, par restaurant. Aucun état. |
| `categories` | catégories de plats, avec leur ordre, par restaurant |
| `menu_items` | plats : nom, prix entier en FCFA, disponible ou non, description, catégorie, photo (JPEG nettoyé) |
| `orders` | commande : carte, téléphone, total, statut, moyen de paiement choisi, caissier qui a pris les espèces, code et essais |
| `order_items` | lignes d'une commande (nom et prix copiés au moment de la commande) |

## Statuts et paiement

`en_attente_paiement` → `payee` → `en_preparation` → `prete` → `servie`

Le passage à `payee` est le seul qui ouvre la cuisine. Il arrive de deux façons :

- **Mobile Money** : webhook de l'opérateur, signature HMAC vérifiée.
- **Espèces** : `receive` (le caissier prend l'argent, un code est créé) puis `confirm-cash` (le client tape le code). Le paiement est alors attribué **au caissier**, pas au client.

Le montant crédité à un caissier n'existe qu'à partir de `confirm-cash`. Avant, la commande n'apparaît ni en cuisine, ni dans les chiffres, ni dans l'historique.

## Routes

**Client** (cookies posés par le scan de la carte)

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/c/{jeton}` | Scan d'une carte : retient la carte, identifie le téléphone et **affiche la page du client** |
| GET | `/api/client/session` | Restaurant, numéro de carte, options (`mobile_money`, `simulation`) |
| GET | `/api/my-orders` | Les commandes de ce téléphone pour la visite en cours (12 h), avec leurs plats |
| POST | `/api/orders/{id}/cancel` | Abandonner une commande non payée, avant que le caissier ait pris l'argent |
| GET | `/api/menu` | Menu du restaurant de la carte |
| POST | `/api/orders` | Créer une commande (`lines`, `payment` = `cash` ou `mobile_money`) |
| GET | `/api/orders/{id}` | Statut d'une commande (`status`, `payment`, `cash_received`) |
| POST | `/api/orders/{id}/payment` | Changer de moyen de paiement (avant paiement, avant encaissement) |
| POST | `/api/orders/{id}/confirm-cash` | Taper le code du caissier : lance la cuisine |

`cash_received` passe à vrai quand le caissier a pris les espèces : c'est le signal pour afficher la zone de saisie du code. L'écran du client (`app/static/client.*`) interroge `/api/my-orders` toutes les 3 secondes.

**Protections côté client** : 3 commandes non payées au plus par téléphone, 10 commandes par 10 minutes au plus par téléphone et 30 par adresse IP, 20 commandes non payées de moins d'une heure par carte, cookies `HttpOnly` et `Secure` en production, et suppression des commandes jamais payées ni encaissées après `STALE_HOURS`. Le Mobile Money n'est proposé que si `MOBILE_MONEY_ENABLED=1` (par défaut seulement en `dev`) : tant que le vrai paiement n'est pas branché, il est refusé côté serveur et caché côté écran.

**Identité et menu (patron)**

| Méthode | Route | Rôle |
|---|---|---|
| GET, PUT | `/api/restaurant` | Lire / modifier le nom, la couleur (`null` = automatique), le mode de service |
| POST, DELETE | `/api/restaurant/logo` | Envoyer (corps = le fichier) ou retirer le logo |
| GET | `/api/theme?color=` | Aperçu : le thème que donnerait cette couleur |
| GET, POST, PATCH, DELETE | `/api/menu/categories…` | Catégories ; `PUT /api/menu/categories/order` pour l'ordre |
| POST, DELETE | `/api/menu/items/{id}/photo` | Photo d'un plat (corps = le fichier) |
| GET | `/media/logo/{slug}`, `/media/dish/{id}` | Images publiques (non sensibles), versionnées donc mises en cache |
| GET | `/api/client/menu` | Menu du client, groupé par catégories dans l'ordre du patron |

**Paiement en ligne**

| Méthode | Route | Rôle |
|---|---|---|
| POST | `/api/orders/{id}/pay-mobile` | Client : démarre le paiement, renvoie la page de paiement du service |
| POST | `/api/payments/webhook/{restaurant}` | Notification du service : **simple déclencheur** de vérification, jamais une preuve |
| GET, PUT, DELETE | `/api/payments/settings` | Patron : relier son compte de paiement (clé chiffrée, jamais renvoyée) |
| POST | `/api/payments/settings/test` | Patron : vérifier que la clé est acceptée |
| POST | `/api/dev/pay/{id}`, `/api/payments/webhook` | Paiement et notification **simulés**, seulement si `ENV=dev` |
| GET | `/healthz` | Contrôle de santé pour l'hébergeur |

**Session**: `POST /api/login` (restaurant, nom, mot de passe), `POST /api/logout`, `GET /api/me`.
`POST /api/login` refuse les champs trop longs (`422` : restaurant 40, nom 80, mot de passe 200 caractères).
`GET /api/me` renvoie `name`, `role`, `must_change_password` et `restaurant` (`null` pour la plateforme). `restaurant` contient
`slug`, `name`, `logo`, `color` (couleur d'accent claire) et `theme` : `{light, dark}`, chacun avec `accent`, `accent_fg` et
`accent_soft` (couleurs `#rrggbb` déjà vérifiées pour les contrastes). Les pages du personnel mémorisent `theme` dans le
navigateur et ne l'appliquent qu'après avoir revérifié chaque couleur.

**Caissier**

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/api/cashier/pending` | Clients en espèces en attente (le code n'apparaît qu'après encaissement) |
| POST | `/api/cashier/{id}/receive` | Encaisser : enregistre le caissier, crée le code |
| POST | `/api/cashier/{id}/new-code` | Nouveau code (client bloqué ou code oublié) |
| POST | `/api/cashier/{id}/undo-receive` | Annuler un encaissement par erreur (lui ou le patron, avant la saisie du code) |

**Cuisine**: `GET /api/kitchen` (commandes payées), `POST /api/kitchen/{id}/next?seen=<étape>` (statut suivant).
`seen` est l'étape que l'écran affichait (`payee`, `en_preparation` ou `prete`). Si la commande a déjà avancé (double clic,
deux écrans), la route répond **`409`** « L'écran vient d'être mis à jour : cette commande a déjà avancé. » et ne fait avancer
rien. Sans `seen`, la commande avance d'une étape sans contrôle. L'écran de la cuisine se recharge sur un `409` ; toute autre
erreur (session expirée, réseau) est affichée.

**Patron** (aussi accessible aux autres rôles pour les routes ci-dessus)

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/api/dashboard` | Chiffres du jour |
| GET | `/api/history?start=&end=` | Résumé jour par jour, 92 jours maximum |
| GET | `/api/history/orders?day=` | Détail des commandes d'un jour |
| GET, POST, PATCH | `/api/menu/items`, `/api/menu/items/{id}` | Gérer le menu |
| GET, POST | `/api/cards`, `/api/cards/{n}/qr.png` | Cartes QR du restaurant |
| GET, POST | `/api/users`, `/api/users/{id}/deactivate`, `/reactivate` | Comptes de l'équipe (la création renvoie un mot de passe provisoire généré, une seule fois) |
| POST | `/api/users/{id}/reset-password` | Nouveau mot de passe provisoire (oubli) : le compte devra le remplacer |
| DELETE | `/api/users/{id}` | Supprimer un compte (définitif ; l'historique des encaissements est conservé) |

**Tous les rôles** : `POST /api/me/password` (changer SON mot de passe, à tout moment ; obligatoire tant que le mot de passe est provisoire). Un compte au mot de passe provisoire n'a accès à rien d'autre (`403 password_change_required`).

**Plateforme** : `GET` et `POST /api/admin/restaurants`, `GET /api/admin/overview`, `GET /api/admin/restaurants/{id}`, `POST …/suspend`, `…/activate`, `…/subscription`, `…/patrons`, `POST /api/admin/users/{id}/reset-password` (patrons seulement), `GET` et `POST /api/admin/admins`, `DELETE /api/admin/users/{id}` (un patron), `DELETE /api/admin/admins/{id}`, `POST /api/admin/restaurants/{id}/delete` (suppression complète, voir `docs/securite.md`).

**Pages** : `/admin`, `/r/{restaurant}/{cuisine|caisse|patron|historique|menu|cartes|comptes}`.

## Identité du restaurant et thème

- **Une couleur suffit.** Le patron envoie son logo : le serveur en extrait la couleur vive dominante (en ignorant le blanc, le noir, les gris et le transparent). Le patron peut la remplacer, ou revenir à « automatique ».
- **Le thème est calculé côté serveur** (`app/theme.py`), clair et sombre, à partir de cette seule couleur : la teinte est gardée, la luminosité est ajustée jusqu'à ce que la couleur soit lisible sur le fond de la page, sur le fond teinté des pastilles, et avec le texte des boutons. Contraste minimum visé : 4,7 pour 4,5 exigé (WCAG AA), vérifié par un test sur des milliers de couleurs, du jaune pâle au noir. Un jaune clair devient un jaune foncé en thème clair, et reste vif en thème sombre.
- **Les images ne sont jamais conservées telles quelles** (`app/images.py`) : relues, vérifiées, redimensionnées (logo 512 px, photo 900 px) et ré-encodées. Cela supprime les métadonnées (position GPS…) et neutralise les fichiers piégés. Seuls PNG, JPEG et WebP sont acceptés (pas de SVG : il peut contenir du code), 5 Mo au plus, et une image « bombe » (énorme une fois ouverte) est refusée.
- **Mode de service** : `table` (« on vous l'apporte ») ou `comptoir` (« venez la récupérer »), pour un restaurant comme pour un fast food. Seul le message au client change.

## Paiement en ligne

Principe : **on ne croit jamais une notification ni le navigateur**. Pour savoir si une commande est payée, le serveur
interroge lui-même le service de paiement avec la clé secrète du restaurant, puis vérifie la transaction, le montant et
la devise (`app/payments.py`, `reconcile` dans `app/main.py`).

1. Le client choisit Mobile Money ; `pay-mobile` crée une transaction chez le service et renvoie sa page de paiement.
2. Une ligne `payments` garde la référence, le montant attendu et l'état (`created`, `paid`, `failed`, `paid_orphan`).
3. Deux déclencheurs de vérification : la notification (propre à chaque restaurant) et le suivi de la commande par le client
   (toutes les 3 à 4 secondes), qui rattrape une notification perdue.
4. Commande réglée **seulement** si le service dit « payé » ET montant et devise correspondent ET la commande est encore en attente.
5. Sinon `paid_orphan` : argent reçu mais non rapproché (autre montant, commande déjà réglée en espèces). Signalé dans les
   journaux, jamais ignoré, jamais compté deux fois.

Les services sont des adaptateurs (`FedaPay` aujourd'hui) derrière une même interface : en ajouter un ne touche pas au reste.
Les clés de paiement sont chiffrées en base (`app/secrets_box.py`) avec `SECRETS_KEY`, qui n'est pas en base.

## Migrations de la base

`schema_migrations` garde les versions appliquées. La version 1 est le schéma de départ ; la version actuelle est la **4**
(2 : mots de passe provisoires, 3 : suppression de compte, 4 : index). Tout changement futur s'écrit comme une
migration numérotée (`MIGRATIONS` dans `app/db.py`), appliquée une fois, **dans une transaction**, après une copie de
sécurité. L'application refuse de démarrer sur une base plus récente qu'elle, ou sur une base d'une ancienne version de développement.

## Décisions de conception

- **La boîte de cartes fait foi.** Pas d'état « libre / occupée » dans le logiciel : moins de pannes, rien à rendre dans le système.
- **Pas de paiement, pas de cuisine**, et pas de crédit au caissier avant la saisie du code par le client.
- **Le caissier ne voit que les clients en espèces.** Le moyen de paiement est choisi par le client à la commande.
- **Le code n'apparaît qu'après « Encaisser »**, pour garder la trace de qui a pris l'argent.
- **Écran du client** : une page web (pas d'application), servie par le scan de la carte, mobile d'abord, en français.
- **Pas de rôle « serveur »** dans cette version : la cuisine marque « servie ».
- **Pas de journal d'activité** retenu pour l'instant ; l'historique garde le caissier de chaque encaissement.
- **Caractères du code** : majuscules et chiffres, sans `0`, `O`, `1`, `I`, `L` (le code se lit à voix haute et se recopie).

## Limites connues

- **Secret de webhook unique** (`PAYMENT_SECRET`) : à terme, un par restaurant, lié à son compte marchand.
- **Images dans la base** : logos et photos sont stockés dans SQLite, sauvegardés avec elle. Pratique pour démarrer ; avec beaucoup de restaurants et de photos, il faudra un stockage d'objets et un CDN.
- **Un seul processus** : les compteurs d'essais de connexion (par compte et adresse, par compte, par adresse) et de notifications sont en mémoire, nettoyés selon l'âge de leur dernière activité (seuil `PRUNE_AT`), SQLite est en mode WAL avec une connexion par fil d'exécution. Au-delà d'un processus, il faudra une base serveur et un stockage partagé pour ces compteurs.
- Le jour des chiffres est compté avec `TZ_OFFSET_HOURS` (un décalage fixe, sans heure d'été).
- Le client suit sa commande par interrogations régulières (pas de notification poussée) ; s'il change de navigateur, il perd le lien avec ses commandes en cours.
- Un encaissement dont le client ne tape jamais le code reste « en attente » : il n'est pas compté, et le patron ne voit qu'un nombre de commandes en attente.
