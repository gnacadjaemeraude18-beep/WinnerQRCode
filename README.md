# WinnerQRCode

Commande par QR code pour restaurant. **Aucune commande n'arrive en cuisine tant qu'elle n'est pas payée.**

## Principe
1. Des cartes QR numérotées sont dans une boîte à l'entrée. Carte dans la boîte = libre, carte sur une table = occupée. Le logiciel ne suit pas l'état des cartes : la boîte fait foi.
2. Le client prend une carte, s'assoit, la scanne et choisit ses plats : la commande passe en `en_attente_paiement`.
3. Le paiement est confirmé : la commande passe en `payee` et apparaît en cuisine. Deux façons : Mobile Money (webhook signé HMAC) ou espèces (un caissier connecté valide l'encaissement, son nom est gardé).
4. Cuisine : `payee` -> `en_preparation` -> `prete` -> `servie`.
5. Le serveur apporte le plat à la table de la carte indiquée à l'écran cuisine.
6. Le client part : la carte retourne dans la boîte. Rien à faire dans le logiciel.

Chaque téléphone ne voit que ses propres commandes.

## Lancer
    pip install -r requirements.txt
    python -m tools.generate_qr 20 http://IP_DE_TON_PC:8000   # crée les cartes + PNG dans qr_out/
    uvicorn app.main:app --host 0.0.0.0 --port 8000
    pytest

Variables : `PAYMENT_SECRET`, `DB_PATH`, `ENV` (`dev` active `/api/dev/pay/{id}`, à mettre sur `prod` en production).

## Comptes du personnel
Un compte par personne, avec un rôle. Le patron a accès à tout.

| Rôle | Accès |
|---|---|
| `caissier` | `/caisse` : voir les commandes en attente, valider les espèces (son nom est enregistré) |
| `cuisine` | `/cuisine` : voir les commandes payées, les faire avancer |
| `patron` | tout, plus `/patron` (chiffres, espèces par caissier) et la gestion des comptes |

Créer le premier compte (patron), puis les autres :

    python -m tools.create_user mama patron
    python -m tools.create_user awa caissier
    python -m tools.create_user chef cuisine

Ensuite le patron gère les comptes depuis la page `/comptes` : créer, désactiver / réactiver, changer un mot de passe (les sessions ouvertes du compte sont alors coupées).
Mots de passe hachés (scrypt), session de 12 h, blocage 5 min après 5 échecs.

## Pages web du personnel
- `/cuisine` : commandes payées, boutons Commencer / Prête / Servie
- `/caisse` : commandes en attente, bouton « Payé en espèces » (2 clics)
- `/comptes` : gestion des comptes (patron)
- `/patron` : chiffre du jour, espèces / Mobile Money, espèces par caissier, plats les plus vendus

## Reste à faire (sur PC)
- [ ] Vraie intégration Mobile Money (Wave / Orange Money / MTN) à la place de `/api/dev/pay`
- [ ] HTTPS + déploiement
