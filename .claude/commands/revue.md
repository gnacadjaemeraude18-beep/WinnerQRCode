---
description: Revue complète en quatre étapes : testeur, relecteur, sécurité, puis développeur
argument-hint: [fichiers ou sujet à examiner ; sinon les changements récents]
---

Fais une revue complète de WinnerQRCode avec les quatre agents du projet, dans cet ordre. Cible : $ARGUMENTS
(si rien n'est précisé : les changements non commités, à défaut ceux du dernier commit).

1. **Agent `testeur`** : lance la suite de tests, cherche les trous, ajoute les tests manquants dans `tests/`, signale les bugs.
   Attends son rapport avant de continuer.
2. **Agents `relecteur` et `securite`**, en parallèle : ils lisent le code (et les tests ajoutés) sans rien modifier.
   Donne à chacun la cible et le rapport du testeur.
3. **Agent `developpeur`** : donne-lui les trois rapports. Il corrige, avec un test pour chaque point, et relance toute la suite.
   Il corrige les failles sans demander, en choisissant l'option la plus sûre et en la documentant. Il ne s'arrête que pour une action
   destructrice ou irréversible, une nouvelle dépendance, ou un changement qui n'est pas la correction d'une faille : transmets-moi alors la question.
4. **Synthèse honnête** : ce qui a été trouvé, ce qui est corrigé, ce qui reste (et pourquoi), le résultat final de la suite de tests,
   et ce qu'aucun agent ne peut confirmer (serveur réel, opérateur de paiement, téléphones, expert externe).

Une fois la suite de tests entièrement verte, commite (messages en français, sans mention d'auteur) puis fais un `git push` sur la branche de travail :
le propriétaire du projet l'a autorisé pour les audits (voir `CLAUDE.md`). Aucune autre branche, aucune pull request.
