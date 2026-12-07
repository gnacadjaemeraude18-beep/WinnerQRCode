# Les agents du projet

Cinq agents spécialisés vivent dans le dépôt (`.claude/agents/`) : quatre pour la revue, un pour l'interface. Ils s'utilisent avec Claude Code.
Les quatre agents de revue se suivent **dans cet ordre** :

```
testeur  →  relecteur  ┐
                       ├→  développeur
            sécurité   ┘
```

| Agent | Rôle | Ce qu'il peut faire | Ce qu'il ne peut pas faire |
|---|---|---|---|
| **testeur** | Prouve que ça marche, cherche comment ça casse | Lancer les tests, **écrire des tests** dans `tests/` | Modifier le code de l'application |
| **relecteur** | Relit : justesse, cohérence, simplicité | Lire, comparer, citer `fichier:ligne` | Modifier quoi que ce soit (outils de lecture seule) |
| **sécurité** | Cherche les failles exploitables | Lire, lancer `ruff`, `bandit`, `pip-audit` | Modifier quoi que ce soit ; afficher un secret |
| **développeur** | Applique les corrections des trois rapports | Modifier le code, les tests, la documentation, faire des commits | Pousser, créer une branche, décider d'un choix de produit |
| **frontend** | Conçoit et écrit l'interface (méthode Frontend Design) | Modifier `app/static/` et `docs/interface.md`, lancer l'application et la photographier | Toucher au code serveur ; intégrer son travail sans accord ; changer l'identité visuelle validée |

Le **frontend** est à part : il ne fait pas partie de la chaîne de revue. On l'appelle pour créer ou améliorer une page, un composant ou le style
(« Utilise l'agent frontend pour la page de suivi de commande »). Il travaille dans une copie séparée du dépôt, vérifie ses pages dans un vrai navigateur
(téléphone, paysage, clair, sombre, texte à 200 %, plusieurs couleurs de logo) et rend des **captures** : c'est vous qui décidez de ce qui est intégré.
La règle « une faille se corrige sans demander » ne s'applique pas à lui, car un changement de design n'est pas une faille.

Le testeur passe en premier : on veut un état des tests avant de relire. Le relecteur et l'agent sécurité lisent en parallèle
(ils ne modifient rien, ils ne se gênent pas). Le développeur passe en dernier, avec les trois rapports sous les yeux.

## Les utiliser

- **Tout enchaîner** : taper `/revue` dans Claude Code, avec une cible facultative (`/revue app/payments.py`, `/revue le paiement Mobile Money`).
  Sans cible, la revue porte sur les changements récents.
- **Un agent seul** : « Utilise l'agent sécurité sur les routes de paiement », « Demande au testeur de couvrir la suppression d'un restaurant ».
- Les agents lisent `CLAUDE.md` : c'est là que sont écrites les règles du projet (invariants, style, git).

## Garde-fous

- Les agents « lecture seule » n'ont **pas** les outils de modification : ce n'est pas une promesse, c'est une limite technique.
  Un test (`tests/test_agents.py`) vérifie que le relecteur et l'agent sécurité n'obtiennent jamais `Edit` ni `Write`.
- **Une faille trouvée par un audit se corrige sans demander** : décision du propriétaire du projet, écrite dans `CLAUDE.md`. Le développeur choisit l'option
  la plus sûre, l'applique avec un test et la documente. Il s'arrête et pose la question seulement pour une action destructrice ou irréversible
  (suppression ou migration de données existantes, clé ou mot de passe réels), une nouvelle dépendance ou un nouveau service, ou un changement qui n'est pas la correction d'une faille.
- Les agents ne poussent jamais eux-mêmes. Une fois la suite entièrement verte, c'est l'orchestrateur (Claude, via `/revue`) qui commite et pousse sur la branche de travail,
  comme l'a autorisé le propriétaire du projet pour les audits.
- Les commits du développeur ne portent aucune mention d'auteur ou de co-auteur.

## Limites à connaître

- Un agent donne un **avis argumenté**, pas une garantie. Un rapport « rien à signaler » ne remplace pas un test réel
  (serveur de production, opérateur de paiement, vrais téléphones) ni un contrôle par un expert de sécurité externe.
- Le testeur et l'agent sécurité peuvent se tromper dans les deux sens (fausse alerte, faille ratée) : relisez les constats importants.
- Les agents ne voient que ce qui est dans le dépôt et l'environnement de travail. Ils ne savent rien de votre serveur réel.
- Chaque revue complète consomme du temps et des ressources : réservez `/revue` aux changements qui comptent (paiement, droits, base de données),
  pas à chaque ligne modifiée.

## Les modifier

Chaque agent est un fichier Markdown avec un en-tête (nom, description, outils) puis ses consignes en français.
Pour changer son comportement, éditez le texte. Pour changer ce qu'il a le droit de faire, éditez la ligne `tools:` : le test
`tests/test_agents.py` vous préviendra si un agent de lecture seule reçoit un outil de modification.
