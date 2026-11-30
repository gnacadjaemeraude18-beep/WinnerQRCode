# WinnerQRCode (SaaS)

Plateforme de commande par QR code pour restaurants. Plusieurs restaurants, isolés les uns des autres, sur le même système.
**Aucune commande n'arrive en cuisine tant qu'elle n'est pas payée.**

## Principe (pour un restaurant)
1. Des cartes QR numérotées sont dans une boîte à l'entrée. Carte dans la boîte = libre, carte sur une table = occupée. Le logiciel ne suit pas l'état des cartes : la boîte fait foi.
2. Le client prend une carte, s'assoit, la scanne, choisit ses plats **et son moyen de paiement (espèces ou Mobile Money)** : la commande passe en `en_attente_paiement`. Il peut changer d'avis tant qu'il n'a pas payé (`POST /api/orders/{id}/payment`).
3. Le paiement est confirmé : la commande passe en `payee` et apparaît en cuisine. Deux façons :
   - **Mobile Money** : l'opérateur confirme par un webhook signé HMAC.
   - **Espèces** : le client donne l'argent au caissier, qui appuie sur « Encaisser » (son nom est gardé). Un **code de 4 caractères** s'affiche chez le caissier, qui le donne au client. Le client le tape sur son téléphone : **c'est cette saisie qui envoie la commande en cuisine**. 5 essais faux maximum, puis le caissier donne un nouveau code.
4. Cuisine : `payee` -> `en_preparation` -> `prete` -> `servie`. Le serveur apporte le plat à la table de la carte.
5. Le client part : la carte retourne dans la boîte. Rien à faire dans le logiciel.

## Plusieurs restaurants (SaaS)
Une seule base, chaque donnée porte son `restaurant_id`. Le restaurant est toujours déduit de la **session** du personnel ou de la **carte scannée** par le client, jamais d'un identifiant envoyé par le navigateur. Des tests vérifient qu'un restaurant ne peut ni lire ni modifier les données d'un autre.

| Compte | Où | Ce qu'il fait |
|---|---|---|
| `admin` (plateforme) | `/admin` | Crée, suspend, réactive des restaurants. N'a pas accès aux données d'un restaurant. |
| `patron` | `/r/<slug>/patron` | Tout dans son restaurant : chiffres du jour, historique, menu, cartes QR, comptes |
| `caissier` | `/r/<slug>/caisse` | Voir **seulement** les commandes dont le client a choisi les espèces. Il appuie sur « Encaisser » (nom enregistré), puis donne au client le code qui s'affiche. Un clic par erreur s'annule (« Annuler l'encaissement », réservé à lui et au patron) tant que le client n'a pas tapé son code. Plusieurs caissiers possibles : une commande ne peut être encaissée qu'une fois, et le second est informé de qui l'a fait. |
| `cuisine` | `/r/<slug>/cuisine` | Commandes payées, les faire avancer |

Un restaurant suspendu : son personnel est déconnecté aussitôt et ses clients ne peuvent plus scanner ni commander.

## Lancer
    pip install -r requirements.txt
    python -m tools.create_admin NOM           # le compte plateforme (une fois)
    BASE_URL=https://ton-domaine uvicorn app.main:app --host 0.0.0.0 --port 8000
    pytest

1. Ouvrir `/admin`, se connecter, créer un restaurant (nom, adresse, patron, nombre de cartes).
2. Le patron ouvre `/r/<adresse>/patron`, puis ajoute son menu (`Menu`), imprime ses cartes (`Cartes QR`) et crée son équipe (`Comptes`).

Variables : `PAYMENT_SECRET`, `DB_PATH`, `TZ_OFFSET_HOURS` (heure locale pour « le jour », 1 par défaut = Bénin), `BASE_URL` (adresse publique mise dans les QR), `ENV` (`dev` active `/api/dev/pay/{id}`, à mettre sur `prod` en production).
La base est un fichier SQLite en mode WAL. Pas de migration : en cas de changement de schéma, repartir d'une base neuve (phase de développement).

## Historique (patron)
Page `/r/<slug>/historique` : période au choix (aujourd'hui, 7 jours, 30 jours, ce mois, ou dates libres, 92 jours max), totaux, résumé jour par jour avec les espèces de chaque caissier, plats les plus vendus, et le détail des commandes d'un jour (heure, carte, plats, moyen de paiement, caissier, montant). Les jours se comptent en heure locale.

## Reste à faire
- [ ] Paiement Mobile Money réel, un compte marchand par restaurant (via un agrégateur), secret de webhook par restaurant
- [ ] Hébergement : HTTPS, sauvegardes de la base, nom de domaine
- [ ] Abonnement et facturation
- [ ] Écran du client (hors périmètre pour l'instant, l'API est prête : `/c/<jeton>`, `/api/menu`, `/api/orders` avec `payment` = `cash` ou `mobile_money`, `/api/orders/{id}/confirm-cash` avec le code du caissier ; `GET /api/orders/{id}` indique `cash_received` : quand c'est vrai, afficher la zone de saisie du code)
