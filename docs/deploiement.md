# Mise en ligne

Ce guide permet de passer du poste de développement à un serveur accessible aux restaurants, **sans rien exposer
de dangereux**. Lisez aussi la liste de contrôle en bas avant d'inviter un premier restaurant.

> **Ce qui n'a pas pu être vérifié dans l'environnement de développement** : la construction de l'image Docker,
> le fonctionnement avec le vrai service FedaPay, l'utilisation sur de vrais téléphones, et le comportement sous forte
> charge. Faites une première installation d'essai avant d'y brancher de vrais clients.

## 1. Ce qu'il faut

- Un **serveur** Linux (1 Go de mémoire suffit pour démarrer) avec Docker et Docker Compose.
- Un **nom de domaine** dont l'adresse (DNS) pointe vers ce serveur, par exemple `commande.mon-domaine.com`.
- Les ports 80 et 443 ouverts. Rien d'autre.

## 2. Installation

```bash
git clone <le dépôt> winnerqr && cd winnerqr
cp .env.example .env
python3 -m tools.make_secrets_key       # (ou via Docker, voir plus bas) : copiez le résultat dans SECRETS_KEY
nano .env                               # BASE_URL=https://commande.mon-domaine.com  et  SECRETS_KEY=...
nano Caddyfile                          # remplacez commande.exemple.com par votre domaine
docker compose up -d --build
docker compose run --rm app python -m tools.create_admin VOTRE-NOM    # votre compte de propriétaire
```

Caddy obtient et renouvelle tout seul le certificat HTTPS (gratuit). L'application refuse de démarrer si `BASE_URL`
n'est pas en `https` ou si `SECRETS_KEY` manque : c'est voulu.

**L'adresse réelle des visiteurs.** Les freins anti-abus (blocage des mauvais mots de passe par adresse) ont besoin de
voir l'adresse du visiteur, pas celle de Caddy. Le `Dockerfile` lance donc uvicorn avec `--proxy-headers --forwarded-allow-ips "*"`,
et Caddy transmet l'adresse réelle (`X-Forwarded-For`). Cela n'est sûr que parce que le port 8000 n'est **pas** publié :
`docker-compose.yml` utilise `expose`, pas `ports`, donc seul Caddy peut parler à l'application. Si vous changez cela
(port 8000 ouvert à internet, autre serveur devant), n'utilisez plus `"*"` : indiquez l'adresse de votre serveur HTTPS,
sinon n'importe qui peut écrire une fausse adresse et échapper au blocage. Vérification : après quelques mauvaises
connexions depuis votre téléphone, `docker compose logs app | grep "connexion échouée"` doit montrer **votre** adresse, pas
celle du réseau Docker (172.x ou 10.x).

**Ne changez plus `BASE_URL` ensuite** : l'adresse est imprimée dans les QR codes des cartes.

## 3. Vérifier que tout est en ordre

```bash
curl -s https://commande.mon-domaine.com/healthz        # {"status":"ok","version":"…","schema":4}
curl -sI https://commande.mon-domaine.com/ | grep -i -E "strict-transport|content-security|x-frame"   # les protections sont là
curl -s -o /dev/null -w "%{http_code}\n" https://commande.mon-domaine.com/docs     # 404 : la documentation de l'API est masquée
```

Puis ouvrez `https://commande.mon-domaine.com/admin`, connectez-vous et créez un premier restaurant.

## 4. Sauvegardes (indispensable)

Une sauvegarde qui reste sur le même disque ne protège pas d'une panne de disque : **copiez-les ailleurs**.

```bash
# Chaque nuit à 3 h (crontab -e) : sauvegarde cohérente + rotation de 14 jours
0 3 * * * cd /chemin/winnerqr && docker compose exec -T app python -m tools.backup /data/backups --keep 14
# Puis copie hors du serveur (exemple avec rsync vers une autre machine, à adapter)
30 3 * * * rsync -a /var/lib/docker/volumes/winnerqr_data/_data/backups/ sauvegarde@autre-machine:/sauvegardes/winnerqr/
```

Les sauvegardes contiennent les clés de paiement **chiffrées**. Gardez `SECRETS_KEY` dans un coffre, **séparée** des
sauvegardes : sans elle, une sauvegarde volée ne permet pas de lire les clés de paiement ; et sans elle, une
restauration oblige chaque restaurant à ressaisir sa clé.

**Restaurer** : `docker compose stop app`, remplacez `/data/winnerqr.db` par la copie choisie, `docker compose start app`.
Testez une restauration **avant** d'en avoir besoin.

## 5. Mettre à jour

```bash
git pull && docker compose up -d --build
```

Si la base doit évoluer, la migration s'applique toute seule **après une copie de sécurité**
(`winnerqr.db.avant-migration-N-…`), en une seule transaction : en cas d'échec, la base reste telle quelle et
l'application ne démarre pas. Elle refuse aussi de tourner sur une base plus récente qu'elle.

## 6. Surveiller

- `https://…/healthz` : à surveiller par un service gratuit (UptimeRobot, Better Stack…), avec alerte par SMS ou email.
- `docker compose logs app | grep winnerqr.security` : connexions échouées, adresses bloquées, **paiements à rembourser**.
- À regarder au moins chaque semaine : toute ligne contenant « à rembourser » ou « montant ou devise inattendus »
  signale de l'argent reçu qui n'a pas pu être rapproché d'une commande. Il ne doit jamais être ignoré.

## 7. Variables d'environnement

| Variable | Rôle | Défaut |
|---|---|---|
| `ENV` | `prod` en production : cookies sécurisés, HSTS, documentation d'API masquée, pas de paiement simulé. L'application refuse de démarrer si `ENV` vaut `dev` et que `BASE_URL` est en https : mettez `ENV=prod`, ou retirez `BASE_URL` | `dev` |
| `BASE_URL` | Adresse publique en https, inscrite dans les QR codes | obligatoire en `prod` |
| `SECRETS_KEY` | Clé qui chiffre les clés de paiement des restaurants | obligatoire en `prod` |
| `DB_PATH` | Fichier de la base | `winnerqr.db` (`/data/winnerqr.db` dans Docker) |
| `MOBILE_MONEY_ENABLED` | Interrupteur général du paiement en ligne | `0` en `prod` |
| `TZ_OFFSET_HOURS` | Décalage horaire pour « le jour » (Bénin = 1) | `1` |
| `TRIAL_DAYS` | Durée de l'essai offert à un nouveau restaurant | `30` |
| `TEMP_PASSWORD_DAYS` | Validité d'un mot de passe provisoire non encore remplacé | `7` |
| `STALE_HOURS` | Délai avant suppression d'une commande jamais payée | `6` |

## 8. Limites à connaître

- **Un seul processus** : les freins anti-abus (essais de connexion, notifications) sont en mémoire. Ne lancez pas
  plusieurs processus tant que ces compteurs ne sont pas partagés. Pour des dizaines de restaurants, c'est largement
  suffisant ; au-delà, il faudra une base serveur (PostgreSQL) et un stockage partagé.
- **Images dans la base** : logos et photos sont stockés dans SQLite. Pratique au début ; à déplacer vers un stockage
  d'objets avec beaucoup de photos.
- **L'abonnement est suivi à la main** : un abonnement expiré ne bloque rien tout seul.

## 9. Valider le paiement FedaPay en sandbox, AVANT d'ouvrir à de vrais clients

**État de la validation (compte Sandbox, 30 novembre 2026)**

| Scénario | État |
|---|---|
| Création d'une transaction et redirection du client vers la page de paiement FedaPay | **Validé** (essai réel, sandbox) |
| Paiement réussi (numéro de test MTN) : la commande passe en « Payée » toute seule, au bon montant | **Validé** (essai réel, sandbox) |
| Paiement refusé : la commande reste en attente, le client peut réessayer ou passer en espèces | À valider |
| Paiement abandonné, ou navigateur fermé juste après avoir payé | À valider |
| Notification (webhook) reçue depuis internet | À valider (impossible sur un PC local) |
| Mode réel, avec un compte FedaPay réel vérifié | À valider |


L'adaptateur FedaPay est écrit d'après leur documentation publique et vérifié contre des réponses **simulées**.
Il n'a jamais parlé au vrai service. Faites ceci avec un compte **de test** (sandbox) :

1. Créez un compte **Sandbox** FedaPay. Chez eux, le test et le réel sont **deux comptes séparés** (pas un interrupteur dans un même compte) : utilisez la page d'inscription Sandbox indiquée dans leur guide de démarrage (docs.fedapay.com). Puis, dans le menu latéral, section « API » : copiez la **clé secrète de test**, qui commence par `sk_sandbox_` (la réelle commence par `sk_live_`). L'application refuse une clé du mauvais monde.
2. Mettez `MOBILE_MONEY_ENABLED=1` dans `.env` puis redémarrez.
3. Dans la page **Paiement en ligne** d'un restaurant d'essai : FedaPay, mode **Test**, collez la clé, cochez
   « Proposer le paiement Mobile Money ». L'activation vérifie la clé auprès de FedaPay : si FedaPay la **refuse**
   (401 ou 403), rien n'est activé. Si FedaPay répond autrement (par exemple 400), la clé est activée avec un
   **avertissement** : ce n'est pas bloquant, le vrai test est le paiement de l'étape 5.
4. Ajoutez l'adresse de notification affichée sur la page dans les réglages de notification de votre compte FedaPay.
5. Passez **une commande en Mobile Money** depuis un téléphone, payez avec un numéro de test de FedaPay, et vérifiez :
   - le client est bien renvoyé sur sa page, et la commande passe en « Payée » **sans rien faire** ;
   - elle apparaît en cuisine, au **bon montant**, et le tableau de bord du patron la compte en « Mobile Money » ;
   - un paiement **refusé** ou **abandonné** laisse la commande en attente, et le client peut réessayer ou passer en espèces ;
   - fermez le navigateur après avoir payé : la commande se règle quand même (c'est la vérification automatique).
6. Regardez les journaux pendant ces essais : aucune ligne « référence incohérente » ni « montant ou devise inattendus ».
   Si elle apparaît, la réponse de FedaPay n'a pas la forme prévue : **arrêtez et corrigez `app/payments.py`** (la forme
   des réponses y est lue à un seul endroit).
7. Seulement ensuite : passez en mode **Réel** avec la clé réelle, et faites **un vrai paiement de faible montant**.

## 10. Incidents

- **La clé de chiffrement a fuité** : `python -m tools.make_secrets_key` pour en générer une nouvelle, puis
  `OLD_SECRETS_KEY=… NEW_SECRETS_KEY=… python -m tools.rotate_secrets_key`, remplacez `SECRETS_KEY` dans `.env`,
  redémarrez, détruisez l'ancienne.
- **La clé de paiement d'un restaurant a fuité** : le patron la révoque chez son service de paiement, puis la
  remplace dans sa page Paiement en ligne.
- **Un compte du personnel est compromis** : le patron génère un nouveau mot de passe provisoire (les sessions sont
  coupées aussitôt et la personne doit en choisir un nouveau), ou désactive / supprime le compte. Pour un patron : le
  propriétaire de la plateforme le fait depuis `/admin`.
- **Un restaurant a été supprimé par erreur** : une copie de la base existe à côté du fichier, nommée
  `winnerqr.db.avant-suppression-<adresse>-<date>`. Arrêtez l'application et restaurez cette copie (voir la section Sauvegardes).
  Ces copies contiennent des données du restaurant : **supprimez-les** si le restaurant a demandé l'effacement de ses données.
- **Un restaurant doit être coupé** : `/admin` → Gérer → Suspendre. Son équipe est déconnectée et ses clients bloqués.

## Liste de contrôle avant le premier vrai restaurant

- [ ] `https://…/healthz` répond « ok » et le certificat HTTPS est valide
- [ ] `ENV=prod`, `BASE_URL` et `SECRETS_KEY` renseignés ; `.env` **absent** du dépôt
- [ ] Mot de passe du propriétaire solide et différent partout ; `SECRETS_KEY` dans un coffre
- [ ] Une sauvegarde automatique tourne **et a été restaurée une fois avec succès**, copie hors du serveur comprise
- [ ] Une alerte prévient si `/healthz` ne répond plus
- [ ] Une commande **en espèces** déroulée de bout en bout **sur de vrais téléphones**, avec un vrai QR code imprimé
- [ ] FedaPay validé en sandbox (section 9) **ou** `MOBILE_MONEY_ENABLED=0` (espèces seulement)
- [ ] Les journaux sont lus au moins chaque semaine
