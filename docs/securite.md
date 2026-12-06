# Sécurité

Ce qui protège le système, face à quelles menaces, et ce qui reste à votre charge.
Chaque protection ci-dessous est vérifiée par un test automatique (`pytest`), sauf mention contraire.

## Les données de chaque restaurant sont isolées

| Menace | Protection |
|---|---|
| Un restaurant lit ou modifie les données d'un autre | Le restaurant vient toujours de la **session** ou de la **carte scannée**, jamais d'un identifiant envoyé par le navigateur ; chaque requête sur une donnée précise filtre aussi par restaurant |
| Le propriétaire de la plateforme voit l'argent des restaurants | Il voit l'**activité** (nombres, dates), jamais les commandes ni les montants |
| Un restaurant suspendu continue de travailler | Ses sessions sont coupées et ses clients bloqués immédiatement |

## Comptes et accès

| Menace | Protection |
|---|---|
| Mot de passe deviné | 8 caractères minimum, mots de passe courants refusés, stockage haché (scrypt), blocage de 5 minutes après 5 échecs sur un compte **depuis une même adresse** (le vrai propriétaire, depuis une autre adresse, n'est pas bloqué), 20 échecs en 10 minutes sur un compte toutes adresses confondues, et 30 en 10 minutes depuis une même adresse tous comptes confondus |
| Session volée | Cookie `HttpOnly`, `Secure` (HTTPS), `SameSite=Strict` pour le personnel ; session de 12 h ; coupée au changement de mot de passe ou à la désactivation |
| Quelqu'un connaît le mot de passe d'un autre | Personne ne choisit le mot de passe d'un autre : le système génère un **provisoire** (nom + poste + 8 caractères au hasard, 31^8 ≈ 850 milliards de combinaisons), affiché une seule fois et jamais gardé en clair. La personne doit le **remplacer à sa première connexion** ; avant, tout est fermé (`403`). Il expire au bout de 7 jours, et d'une heure une fois utilisé |
| Un collègue devine le provisoire d'après le nom et le poste | La partie lisible n'est qu'un repère : la sécurité vient des 8 caractères aléatoires, et l'essai est limité (5 échecs par compte et par adresse, 20 par compte, 30 par adresse) |
| Le créateur du compte l'utilise avant la personne | Limite connue : tant que la personne ne s'est pas connectée, quelqu'un qui connaît le provisoire pourrait le faire. La page Comptes montre « jamais connecté » pour le repérer, et le provisoire expire |
| Mot de passe oublié | Le patron (pour son équipe) ou le propriétaire (pour un patron) génère un **nouveau provisoire** ; l'ancien et les sessions sont coupés, et le changement est de nouveau obligatoire. Chacun peut aussi changer le sien à tout moment |
| Employé qui part | **Désactiver** (réversible) ou **supprimer** (définitif). Le nom d'un caissier qui a encaissé reste dans l'historique (« awa (supprimé) »), car on doit toujours savoir qui a pris quel argent |
| Suppression d'un restaurant par erreur | Le restaurant doit être **suspendu**, son adresse **retapée à la main**, aucun paiement en ligne ne doit rester à régler, et une **copie de sécurité de la base** est faite juste avant |

## Attaques sur le site

| Menace | Protection |
|---|---|
| Un autre site déclenche des actions à la place de l'utilisateur (CSRF) | Toute requête qui modifie une donnée est refusée si son origine n'est pas notre propre site |
| Injection de code dans les pages (XSS) | Contenu Politique de sécurité strict (aucun script en ligne), données affichées uniquement comme du texte, test qui interdit les écritures dangereuses dans le code des pages |
| Intégration du site dans une page piégée | `X-Frame-Options: DENY`, `frame-ancestors 'none'` |
| Fichier piégé envoyé comme logo ou photo | L'image est relue, redimensionnée et ré-encodée ; seuls PNG, JPEG, WebP ; 5 Mo ; images « bombes » refusées ; pas de SVG |
| Requêtes géantes | Taille limitée (100 Ko pour les données, 6 Mo pour les images) |
| Informations révélées par une erreur | Les erreurs internes renvoient un message générique ; documentation de l'API masquée en production |
| Mauvaise configuration en production | L'application refuse de démarrer sans adresse `https` ni clé de chiffrement |

## Argent

| Menace | Protection |
|---|---|
| Fausse confirmation de paiement | Le serveur **interroge lui-même** le service de paiement avec la clé du restaurant ; une notification ne prouve rien |
| Montant ou devise différents | La commande n'est **pas** réglée ; le paiement est marqué « à rapprocher » et signalé dans les journaux |
| Paiement reçu pour une commande déjà réglée | Marqué « à rembourser », jamais ignoré, jamais compté deux fois |
| Rejeu d'une notification | Sans effet : le règlement est idempotent |
| Vol de la base de données | Les clés de paiement y sont **chiffrées** ; la clé de chiffrement est hors de la base |
| Caissier qui valide sans argent | Le client doit taper le code que le caissier lui donne ; l'encaissement n'est crédité qu'à cette saisie ; chaque encaissement porte le nom du caissier |
| Commandes en attente de paiement envoyées en masse (en changeant de cookie) | 3 par téléphone, 20 par carte (seules comptent celles de la dernière heure : un blocage dure au plus une heure) et 500 par restaurant ; 30 commandes en 10 minutes par adresse IP, tous cookies confondus (seuil large : le wifi d'un restaurant partage une adresse). Les commandes jamais encaissées disparaissent après `STALE_HOURS` |
| Commande encaissée en espèces dont le client n'a jamais tapé le code | Jamais supprimée : l'argent a été pris et le patron en est alerté. Elle ne compte plus dans le plafond de la carte au bout d'une heure |
| Paiement en ligne reçu deux fois en même temps (notification + suivi du client) | Le paiement est réservé (`created` vers `paid`) dans la même transaction que le règlement de la commande : le second appel ne peut rien écraser |
| Code d'encaissement tapé juste après l'annulation de l'encaissement | Le règlement en espèces exige que l'encaissement soit encore en place |
| Identifiant géant dans une URL (`/api/orders/9999…`) | Réponse 404 (un nombre trop grand pour la base ne correspond à rien) ; dans un corps de requête : 422 |
| Devinette du code d'encaissement | 5 essais par commande, puis nouveau code ; unique parmi les commandes en attente |
| L'argent passe par la plateforme | **Non** : il va directement sur le compte de paiement de chaque restaurant |
| Plat à 0 FCFA ou commande au total nul | Le prix d'un plat doit être d'au moins 1 FCFA (création et modification). Une commande dont le total est nul est refusée (cas d'un ancien plat gratuit) : aucun montant nul ne part vers le service de paiement |
| Serveur public resté en `ENV=dev` (paiement simulé ouvert à tous) | L'application refuse de démarrer si `ENV` vaut `dev` et que `BASE_URL` est une adresse https. Mettez `ENV=prod`, ou retirez `BASE_URL` |
| Deux clics simultanés sur « Payer » ouvrant deux paiements chez le service | Le serveur réserve d'abord une ligne de paiement (sans adresse) dans une transaction verrouillée ; une requête concurrente reçoit « paiement en cours d'ouverture » (409). Une réservation échouée est supprimée ; une réservation de plus de 2 minutes est jugée abandonnée. Une réservation n'est jamais vérifiée ni réglée comme un paiement |
| Réservation de paiement orpheline (processus arrêté entre la réservation et l'appel au service) | Une réservation sans adresse de paiement de plus de 2 minutes ne compte plus comme « paiement en cours » pour l'annulation, la suppression des réglages de paiement et la suppression d'un restaurant. Une ligne avec adresse de paiement compte toujours (30 minutes) |
| Appels répétés à « Payer » quand le service de paiement échoue (chaque appel occupe un fil jusqu'à 8 s) | 5 échecs de création en 10 minutes par commande, puis réponse 429 « payez en espèces ». Compteur en mémoire, nettoyé comme les autres |
| Annulation et paiement simultanés | L'annulation vérifie l'absence de paiement et supprime la commande dans une seule transaction verrouillée ; « Payer » relit le statut de la commande sous le même verrou. Toute erreur inattendue à l'ouverture d'un paiement libère la réservation et renvoie un message clair (502), sans détail interne |

## Ce qui reste à votre charge, et ce qui n'est pas couvert

- **Verrou de compte** : 20 échecs de connexion en 10 minutes sur un compte le bloquent pour toutes les adresses. Un
  attaquant peut donc gêner un compte précis pendant 10 minutes. C'est un compromis décidé (il empêche de deviner un mot de passe).
- **`ENV=dev` sans `BASE_URL`** : l'application démarre et propose le paiement simulé. Cette combinaison ne doit jamais
  servir sur un serveur public ; le refus de démarrer ne couvre que le cas où `BASE_URL` est une adresse https.
- **Adresse IP derrière un relais** : les plafonds par adresse utilisent l'adresse vue par l'application. Derrière un
  relais (nginx, etc.), configurez-le pour que cette adresse soit celle du client, sinon tous les clients en partagent une.

- **Le serveur lui-même** : mises à jour du système, pare-feu, accès SSH par clé. Rien ici ne s'en occupe.
- **Les sauvegardes hors du serveur** et **la garde de `SECRETS_KEY`** (voir `docs/deploiement.md`).
- **L'adaptateur FedaPay n'a jamais été essayé contre le vrai service** : à valider en sandbox (section 9 du guide). Une clé de test collée en mode réel (ou l'inverse) est refusée.
- **Pas de double authentification** pour les comptes patron et propriétaire. Pour la plateforme, c'est le prochain ajout
  à envisager si le nombre de restaurants grandit.
- **Pas de journal d'activité** des actions du personnel (qui a modifié quel prix, quel compte). Il a été écrit puis
  mis de côté sur décision ; l'historique conserve le caissier de chaque encaissement.
- **Pas de test d'intrusion par un tiers.** Les protections ci-dessus sont vérifiées par les tests du projet, pas par un
  audit indépendant. Avant de manipuler beaucoup d'argent, un audit externe est recommandé.
- **Conformité** : règles sur les données personnelles et sur l'encaissement dans votre pays, à vérifier de votre côté.
