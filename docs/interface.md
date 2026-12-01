# Interface : principes et réglages

Toutes les pages sont du HTML/CSS/JavaScript simple, sans outil de compilation : on modifie un fichier, on recharge.

## Deux feuilles de style

| Fichier | Pages |
|---|---|
| `app/static/style.css` | Écrans du personnel : caisse, cuisine, patron (7 pages), propriétaire |
| `app/static/client.css` | Écran du client (menu, paiement, suivi de commande) |

## Idée directrice : le bon de commande

Un seul élément marquant, repris partout : le **ticket** au bord dentelé et à la ligne pointillée.
Il sert de carte de commande à la cuisine, à la caisse et chez le client. Tout le reste reste calme.

- Neutres : gris pierre chauds et encre (jamais de noir ou de blanc purs).
- **Un seul accent : la couleur du restaurant.** Le serveur la déduit du logo et vérifie les contrastes en clair et en
  sombre ; `staff.js` (personnel) et `client.js` (client) l'injectent dans `--accent`, `--accent-fg`, `--accent-soft`.
- Couleurs d'état fixes (attente, information, réussite, erreur), avec leur version sombre.
- Polices du système uniquement : la politique de sécurité interdit les polices externes, et c'est plus rapide en
  réseau lent. Chiffres alignés (`tabular-nums`) pour tous les montants. Police à chasse fixe réservée aux codes.
- Thème sombre automatique (`prefers-color-scheme`).

## Cuisine

Tableau à trois colonnes (Nouvelles, En préparation, Prêtes). Le temps d'attente passe à l'ambre après 10 minutes et au
rouge après 20 (`LATE_AFTER` dans `cuisine.js`). L'écran envoie l'étape qu'il affiche : si la commande a déjà avancé
(double clic, deux écrans), le serveur répond 409 et l'écran se met à jour au lieu de sauter une étape.

## Composants communs (`staff.js`)

`banner(texte, "ok"|"warn"|"bad")`, `pill(texte, "ok"|"wait"|"info"|"bad")`, `fcfa()`, `el()`. L'en-tête, la navigation du
patron et le menu de la personne connectée sont construits par `buildShell()` à partir de `data-page`, `data-title`,
`data-nav`, `data-live` et `data-wide` posés sur `<body>` : une nouvelle page ne demande qu'un fichier HTML de 10 lignes.

## Règles à garder

- Afficher les données avec `textContent` (jamais de HTML construit à partir de données) : un test le vérifie.
- Pas de script ni de gestionnaire d'événement en ligne dans les pages HTML : un test le vérifie.
- Les styles se mettent dans les feuilles de style. Seules exceptions : l'aperçu de « Mon restaurant » (couleurs calculées
  par le serveur) et la largeur des barres proportionnelles aux données.
- Textes : phrases simples, verbes d'action constants (le bouton « Encaisser » donne « Encaissé »), erreurs qui disent
  quoi faire, écrans vides qui invitent à agir. Pas de points médians, de flèches ni de majuscules en étiquette.
- Contrastes : au moins 4,5 contre le fond pour tout texte, dans les deux thèmes.
