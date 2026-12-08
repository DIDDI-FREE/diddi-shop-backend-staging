# Portefeuille vendeur : cadrage

**Statut :** cadrage validé le 2026-12-08 (réponses de l'utilisateur en section 8), rien n'est codé.
**Modèle :** le portefeuille restaurant de DiddiFood (`diddifood-backend/app/modules/wallets`), lu le 2026-12-08.
**Hors sujet :** la retenue d'argent (séquestre) est reportée en V2 ; ce document ne la construit pas, il la rend possible par un réglage.

## 1. Pourquoi

Aujourd'hui Shop ne sait pas ce qu'il doit à un vendeur : une commande payée est seulement `HELD`, une étiquette sans solde. `request_release` lève `NotImplementedError` et le champ `net_seller_minor` lu par `finance.py` n'est écrit nulle part. Même la confirmation d'un avantage Rewards envoie `professional_payout_minor = 0`, faute de part vendeur calculée.

Règle de coord déjà décidée (D13/D14) : chaque service tient le portefeuille de ses professionnels ; DiddiPay encaisse le client puis verse quand le professionnel retire.

## 2. Décisions déjà prises (utilisateur, 2026-12-08)

| Sujet | Décision |
| --- | --- |
| Modèle | Imiter DiddiFood |
| Commission | Une variable de configuration (`DIDDI_SHOP_SELLER_COMMISSION_BPS`, existe déjà, 1000 = 10 %), pas une valeur codée |
| Quand créditer | À la livraison confirmée (code PIN de l'acheteur), jamais au paiement |
| Délai avant retrait | `DIDDI_SHOP_SELLER_FUNDS_HOLD_HOURS` : 0 en V1 (directement `available`), N heures en V2 (`pending` puis balayage) |
| Solde négatif | Autorisé (dette du vendeur), contrairement à Food. Un retrait exige `available` ≥ montant, donc un solde négatif bloque les retraits |
| Retenue d'argent | V2, à concevoir plus tard |

## 3. Données

### 3.1 Portefeuille

Un `SellerWallet` par **boutique** (`shop_id`), comme Food (un par restaurant). Un propriétaire de plusieurs boutiques a donc plusieurs portefeuilles et configure un bénéficiaire par boutique. Décision de l'utilisateur.

| Champ | Sens |
| --- | --- |
| `pending_balance` | gagné, pas encore retirable (délai V2) |
| `available_balance` | retirable ; **peut être négatif** |
| `reserved_balance` | bloqué par un retrait en cours ; jamais négatif |
| `owner_id` | propriétaire de la boutique à la création du portefeuille (contrôle d'accès) |
| `beneficiary` | réseau (`orange`, `wave`, `mtn`, `moov`) et numéro, envoyés à DiddiPay comme `beneficiary_destination` |

### 3.2 Registre de lignes

Table de lignes jamais modifiées ; les soldes sont la somme des deltas. Chaque ligne : `entry_type`, `amount_minor`, `pending_delta`, `available_delta`, `reserved_delta`, `order_id`, `withdrawal_id`, `idempotency_key` (unique), `metadata`.

| `entry_type` | Quand | Deltas |
| --- | --- | --- |
| `order_pending` | livraison, délai > 0 | pending + net |
| `order_available` | livraison, délai = 0 | available + net |
| `order_released` | balayage après le délai, sans réclamation ouverte | pending − net, available + net |
| `order_reversed` | remboursement d'une commande déjà créditée | voir 4.3 |
| `withdrawal_reserved` | demande de retrait | available − montant, reserved + montant |
| `withdrawal_succeeded` | callback `payout.succeeded` | reserved − montant |
| `withdrawal_released` | callback `payout.failed` | available + montant, reserved − montant |
| `rewards_bonus` | action `credit_professional` de Rewards (plus tard) | available + montant |

Clés d'idempotence, sur le modèle de Food : `diddishop:order:{order_id}:seller-earning:v1`, `diddishop:order:{order_id}:seller-reversal:{refund_id}`, `wallet:withdrawal:{id}:reserved`, `diddishop:rewards-action:{action_id}`.

### 3.3 Snapshot financier de la commande

Figé **à la création de la commande**, jamais recalculé (même idée que `financial_breakdown` de Food) :

| Champ | Valeur |
| --- | --- |
| `items_total_minor` | articles (hors livraison) |
| `delivery_fee_minor` | revient à DiddiSend, pas au vendeur |
| `discount_minor` | remise Rewards, financée par Diddi |
| `commission_bps` | lu dans la configuration à la création |
| `commission_minor` | `items_total_minor × commission_bps / 10000`, arrondi selon la règle monétaire (francs entiers) |
| `seller_net_minor` | `items_total_minor − commission_minor` |
| `sha256` | empreinte du snapshot |

La commission porte sur les articles seuls (livraison exclue) et la remise Rewards n'est pas déduite de la part vendeur, car Diddi la finance (`diddi_contribution_minor` côté Rewards). `seller_net_minor` alimente aussi `professional_payout_minor` de la confirmation Rewards, aujourd'hui à 0.

## 4. Flux

### 4.1 Crédit à la livraison

`delivery.delivered` (déjà traité par `DeliveryService.apply_event`) crée la ligne `order_available` ou `order_pending` selon `SELLER_FUNDS_HOLD_HOURS`. Idempotent par clé. Un crédit refusé (snapshot absent) est marqué litige et journalisé, jamais deviné.

### 4.2 Passage en `available` (V2)

Un balayage périodique passe `pending` en `available` quand `delivered_at + délai` est écoulé **et** qu'aucune réclamation n'est ouverte sur la commande (le module `claims` le sait). Délai à 0 : le balayage ne fait rien.

### 4.3 Remboursement d'une commande déjà créditée

Réclamation décidée en faveur de l'acheteur, ou remboursement après livraison. Shop écrit `order_reversed` pour la part vendeur : `seller_net_minor × remboursé / total` (proportionnelle, arrondie selon la règle monétaire). La ligne retire d'abord `pending`, puis `available`, **et laisse `available` passer sous zéro** (décision 2). Un remboursement d'une commande jamais créditée n'écrit rien. Un solde négatif se résorbe avec les ventes suivantes.

Les remboursements avant livraison (annulation, expiration) ne touchent pas le portefeuille : rien n'avait été crédité.

### 4.4 Retrait

Copie du parcours de Food :
1. **Devis** (`POST /v1/seller/wallet/withdrawal-quotes`) : montant, frais DiddiPay, net ; valable 15 minutes.
2. **Demande** (`POST /v1/seller/wallet/withdrawals`, `Idempotency-Key`) : refuse si pas de bénéficiaire, si `available` < montant (donc si négatif), si montant < minimum, ou **si une réclamation est ouverte sur une commande déjà créditée de cette boutique** (409 `WITHDRAWAL_BLOCKED_BY_CLAIM`, V1). Réserve avant tout appel externe.
3. **Appel DiddiPay** `POST /payouts` : `business_reference`, `beneficiary_reference` (identifiant du vendeur), `beneficiary_destination` (réseau et numéro), `amount` (montant demandé moins les frais Shop), `metadata` de contrôle. Scope `diddipay:payouts:write`.
4. **Panne ou résultat inconnu** : le retrait passe `processing`, l'argent reste réservé, un worker réconcilie avec délais croissants (`GET /payouts?business_reference=`).
5. **Callback** `payout.succeeded|failed|disputed` : solde ou rend la réserve. Un statut final contradictoire est refusé.

**Frais :** DiddiPay n'a aucun champ de frais de retrait : ni dans la demande de payout ni dans sa réponse (il note seulement ses frais de processeur dans sa comptabilité, à l'encaissement). Les frais sont donc ceux de Shop (`SELLER_WITHDRAWAL_FEE_XOF`), annoncés dans le devis et retranchés du montant envoyé, comme Food. Le minimum est aussi celui de Shop.

À contrôler au code : l'adaptateur de Food n'envoie pas `beneficiary_destination`, alors que DiddiPay l'exige hors local/test. Shop l'envoie. Pas vérifié que les retraits Food passent en staging.

### 4.5 Bonus Rewards

Quand Shop traitera les `actions` des faits (D-087) : une ligne `rewards_bonus`, directement `available`, idempotente par `action_id`, puis confirmation à Rewards. Les bonus ne sont jamais repris.

## 5. API

| Route | Qui | Rôle |
| --- | --- | --- |
| `GET /v1/seller/shops/{shop_id}/wallet` | vendeur | soldes de la boutique |
| `GET /v1/seller/shops/{shop_id}/wallet/entries` | vendeur | lignes, filtre par commande |
| `PUT /v1/seller/shops/{shop_id}/wallet/beneficiary` | vendeur | réseau et numéro |
| `POST /v1/seller/shops/{shop_id}/wallet/withdrawal-quotes`, `POST .../withdrawals`, `GET .../withdrawals/{id}` | vendeur | retrait |
| `POST /internal/webhooks/diddipay-payouts` | DiddiPay (signé) | résultat du virement |
| `GET /v1/admin/seller-wallets?negative=true` | support / admin | vendeurs en négatif, dette totale |
| `PUT /v1/admin/seller-wallets/{shop_id}/beneficiary` | admin, audité | changement de bénéficiaire avec raison |

## 6. Réglages

`DIDDI_SHOP_SELLER_COMMISSION_BPS` (1000), `DIDDI_SHOP_SELLER_FUNDS_HOLD_HOURS` (0), `DIDDI_SHOP_SELLER_MIN_WITHDRAWAL_XOF`, `DIDDI_SHOP_SELLER_WITHDRAWAL_FEE_XOF` (frais fixés par Shop), `DIDDI_SHOP_WITHDRAWAL_RECONCILIATION_INTERVAL_SECONDS` (60, 0 coupe), `DIDDI_SHOP_WALLET_FUNDS_RELEASE_INTERVAL_SECONDS` (60, 0 coupe).

## 7. Découpage proposé

| Lot | Contenu | Dépend de |
| --- | --- | --- |
| W1 | Snapshot financier à la création, `seller_net_minor` envoyé à Rewards | rien |
| W2 | Portefeuille, registre, migration, crédit à la livraison, lecture des soldes | W1 |
| W3 | Remboursement : `order_reversed`, solde négatif, liste admin | W2 |
| W4 | Bénéficiaire, devis, retrait, appel DiddiPay, callback, réconciliation | W2 |
| W5 | Délai : `order_pending` et balayage `order_released` (V2, réglage > 0) | W2 |
| W7 | Rattrapage : crédit unique des commandes déjà livrées | W2 |
| W6 | Actions Rewards : lignes `rewards_bonus` et confirmation | W2 et tickets 320/321 |

Chaque lot : tests, décision dans `DECISIONS.md`, doc, branche à part, aucun push sans demande.

## 8. Réponses de l'utilisateur (2026-12-08)

1. **Un portefeuille par boutique** (plus logique).
2. **Commission sur les articles seuls**, livraison exclue, remise Rewards non déduite : oui.
3. **Remboursement partiel :** part vendeur reprise au prorata : oui.
4. **Frais et minimum de retrait : propres à DiddiShop.** Vérifié : DiddiPay n'a pas de frais de retrait à reprendre, donc Shop les fixe (section 4.4).
5. **Retraits bloqués tant qu'une réclamation est ouverte** sur une commande déjà créditée : **dès la V1**.
6. **Commandes déjà livrées avant le déploiement : créditées rétroactivement** (lot W7).

### Rattrapage (W7)

Un balayage unique et idempotent crédite les commandes déjà `DELIVERED` ou `CLOSED` sans remboursement, avec la clé habituelle du crédit. Ces commandes n'ont pas de snapshot : il est calculé une fois avec la commission en vigueur au moment du rattrapage, marqué `backfilled: true`, puis figé. Une commande avec réclamation ouverte est créditée en `available` comme les autres : le blocage de retrait (point 5) la couvre. À lancer après le déploiement de W2, par une commande d'exploitation (pas au démarrage), et à compter avant de l'exécuter.

## 9. Limites connues

- Pas de séquestre : en V1 le vendeur peut retirer dès la livraison, et un remboursement postérieur crée une dette. Voir la décision sur le solde négatif.
- Rien n'est vérifié contre DiddiPay staging (retrait réel, `beneficiary_destination`).
- Le callback `payout.*` suppose que DiddiPay connaît l'URL de Shop dans `PAYMENT_CALLBACK_TARGETS` : à confirmer par ticket.
