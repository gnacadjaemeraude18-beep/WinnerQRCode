# Interface : principes et réglages

Toutes les pages sont du HTML, du CSS et du JavaScript simples, sans outil de compilation : on modifie un fichier, on recharge.

## Deux feuilles de style

| Fichier | Pages |
|---|---|
| `app/static/style.css` | Écrans du personnel : caisse, cuisine, patron (7 pages), propriétaire |
| `app/static/client.css` | Écran du client : menu, paiement, suivi de commande |

## La direction

Chaleureuse et vive, comme une application de restauration : de grands blocs de couleur, des titres expressifs, des formes
arrondies, des prix en bleu. Choisie avec l'aide de la base de recommandations de UI UX Pro Max (style « Vibrant & Block-based »).

- **La couleur du restaurant porte l'interface.** Le serveur la déduit du logo et vérifie les contrastes en clair et en
  sombre ; `staff.js` et `client.js` l'injectent dans `--accent`, `--accent-fg`, `--accent-soft`. Elle sert aux boutons, à
  l'onglet actif, au bandeau du client et au grand bloc du tableau de bord. Le fond de page en prend une légère teinte.
- `staff.js` mémorise cette couleur dans le navigateur (`localStorage`, clé `brand:<restaurant>`) pour que l'écran de
  connexion soit déjà aux couleurs du restaurant dès la deuxième visite.
- Titres en **Bricolage Grotesque**, texte en **DM Sans**, hébergées dans `app/static/fonts/` (la politique de sécurité
  interdit les polices externes). Licence libre SIL OFL : les fichiers `LICENSE-*.txt` doivent rester avec les polices.
- Prix et chiffres en `tabular-nums`. Prix en bleu (`--money`), couleurs d'état fixes (attente, information, réussite, erreur).
- Thème sombre automatique (`prefers-color-scheme`), contrastes calculés pour chacun.
- Rayons d'arrondi : 12 px (boutons, champs), 20 px (cartes), 28 px (grand bloc), pastilles rondes.

## L'écran du client

Un bandeau d'accueil aux couleurs du restaurant : logo, nom, numéro de carte, une phrase selon le mode de service (à table ou
au comptoir) et les moyens de paiement acceptés (espèces, Mobile Money si activé). Seule la barre des catégories reste collée
en haut pendant le défilement. Un plat sans photo montre son initiale sur un dégradé de la couleur du restaurant.

## La carte QR imprimable

Chaque carte (page « Cartes QR ») est une carte de marque : bandeau de la couleur du restaurant avec son logo, QR code,
« Scannez pour commander », numéro de la carte en grand. À l'impression : deux cartes par ligne, couleurs conservées
(`print-color-adjust: exact`). Tester l'impression avec « Enregistrer en PDF ».

## Cuisine

Tableau à trois colonnes (Nouvelles, En préparation, Prêtes). Le temps d'attente passe à l'ambre après 10 minutes et au
rouge après 20 (`LATE_AFTER` dans `cuisine.js`), en couleur **et** en minutes. L'écran envoie l'étape qu'il affiche : si la
commande a déjà avancé (double clic, deux écrans), le serveur répond 409 et l'écran se met à jour au lieu de sauter une étape.

## Composants communs (`staff.js`)

`banner(texte, "ok"|"warn"|"bad")`, `pill(texte, "ok"|"wait"|"info"|"bad")`, `fcfa()`, `el()`. L'en-tête, la navigation du
patron, le lien « Aller au contenu » et le menu de la personne connectée sont construits par `buildShell()` à partir de
`data-page`, `data-title`, `data-nav`, `data-live` et `data-wide` posés sur `<body>`. Tout champ sans étiquette visible reçoit
son texte d'aide comme nom accessible (`labelFields`).

## Règles à garder

- Afficher les données avec `textContent` (jamais de HTML construit à partir de données) : un test le vérifie.
- Pas de script ni de gestionnaire d'événement en ligne dans les pages HTML : un test le vérifie.
- Les styles vont dans les feuilles de style. Exceptions : l'aperçu de « Mon restaurant » (couleurs calculées par le serveur)
  et la largeur des barres proportionnelles aux données.
- **Contrastes.** Texte normal : au moins 4,5 contre son fond, dans les deux thèmes. Piège : un fond *translucide* de la
  couleur du restaurant ou un cercle décoratif qui passe derrière du texte l'éclaircit et peut le faire passer sous le seuil.
  Pour les pastilles sur un fond de couleur, utiliser un contour plutôt qu'un fond translucide ; décors à 8 % au plus.
- Zones tactiles d'au moins 44 px ; retour visible à l'appui (variation de luminosité, jamais de déplacement) ;
  `:focus-visible` toujours visible ; défilement doux seulement si « réduire les animations » n'est pas demandé.
- Chargement : des squelettes (`.skel`), pas de texte « Chargement… » seul.
- Textes : phrases simples, verbes d'action constants (le bouton « Encaisser » donne « Encaissé »), erreurs qui disent quoi
  faire, écrans vides qui invitent à agir.

## Vérifier à l'œil

Lancer l'application avec une base de démonstration et photographier chaque écran avec Playwright, en 375 px, en paysage,
en thème clair et sombre, avec « réduire les animations » et avec le texte à 200 %. Essayer plusieurs couleurs de logo
(jaune vif, rouge, bleu, gris) : le serveur ajuste la couleur, mais c'est l'œil qui juge l'équilibre.
