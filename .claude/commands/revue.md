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
   S'il rencontre une décision de produit (données, droits, paiement, dépendance), il s'arrête et pose la question : transmets-la-moi.
4. **Synthèse honnête** : ce qui a été trouvé, ce qui est corrigé, ce qui reste (et pourquoi), le résultat final de la suite de tests,
   et ce qu'aucun agent ne peut confirmer (serveur réel, opérateur de paiement, téléphones, expert externe).

Ne fais aucun `git push`, aucune branche ni pull request : demande-moi d'abord.
