# WinnerQRCode

Commande par QR code pour restaurant. **Aucune commande n'arrive en cuisine tant qu'elle n'est pas payée.**

## Principe
1. Des cartes QR numérotées sont posées à l'entrée. Chaque client en prend une.
2. Il la scanne : la session est verrouillée sur son téléphone (une photo du QR ne sert à rien).
3. Il choisit ses plats : la commande passe en `en_attente_paiement`.
4. Le paiement est confirmé (webhook signé HMAC) : la commande passe en `payee` et apparaît en cuisine.
5. Cuisine : `payee` → `en_preparation` → `prete` → `servie`.
6. Le client part : le personnel rend la carte, le numéro redevient `libre`.

## Lancer
    pip install -r requirements.txt
    python -m tools.generate_qr 20 http://IP_DE_TON_PC:8000   # crée les cartes + PNG dans qr_out/
    uvicorn app.main:app --host 0.0.0.0 --port 8000
    pytest

Variables : `STAFF_KEY`, `PAYMENT_SECRET`, `DB_PATH`, `ENV` (`dev` active `/api/dev/pay/{id}`, à mettre sur `prod` en production).

## Reste à faire (sur PC)
- [ ] Vraie intégration Mobile Money (Wave / Orange Money / MTN) à la place de `/api/dev/pay`
- [ ] Interface web : menu client, écran cuisine, tableau de bord patron
- [ ] Expiration automatique des sessions inactives
- [ ] HTTPS + déploiement
