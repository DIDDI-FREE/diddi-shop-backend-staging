# Parcours checkout et commande

Ce parcours décrit l’orchestration DiddiShop. Les systèmes externes restent
propriétaires de leurs propres statuts.

## Séquence

```text
Acheteur
  │
  ├─ panier et campagne explicite éventuelle
  │
  ▼
DiddiShop checkout
  ├─ vérifie catalogue et stock
  ├─ fige prix, frais et devise XOF
  ├─ quote/réserve Rewards si demandé
  ├─ crée PaymentIntent DiddiPay avec clé stable
  └─ crée une commande par boutique
        │
        ▼
  payment.succeeded
        │
        ▼
  TO_CONFIRM → TO_PREPARE
                     │
                     │ vendeur signale « prête » dans l’application
                     ▼
              POST /v1/orders/{id}/ready
                     │
                     ▼
              DiddiShop crée DiddiSend
```

## Règles de reprise

1. Le client fournit `idempotency_key` à `POST /v1/checkouts`.
2. Après un timeout DiddiPay, DiddiShop relit l’intention ou réutilise la
   même clé ; il ne crée pas une nouvelle intention aveuglément.
3. Un checkout multi-boutiques produit un agrégat de commande par boutique,
   avec ses propres références logistiques.
4. Une confirmation de paiement ne confirme pas que le vendeur a préparé le
   colis.
5. Le vendeur ne crée pas directement la livraison. Il signale que la commande
   est prête via `POST /v1/orders/{order_id}/ready`.
6. DiddiShop valide le passage à `READY_FOR_PICKUP`, appelle immédiatement
   DiddiSend avec `shop:create-delivery:{order_id}:1` et persiste `delivery_id`.
7. Un rejeu du signal vendeur est idempotent : si la projection existe déjà,
   DiddiShop ne crée pas une seconde livraison.
8. `POST /v1/deliveries/orders/{order_id}` reste une opération de reprise
   contrôlée pour l’exploitation ; l’application vendeur ne doit pas l’appeler.

## Téléphone et rejeu de paiement

Le paiement transmet `recipient_phone` sous le nom DiddiPay `customer_phone`.
Le retry récupère la donnée conservée ; s'il ne trouve aucun téléphone valide,
il répond `422 PAYMENT_PHONE_REQUIRED` sans tenter un nouveau paiement.

Un retry HTTP 200 ne prouve pas qu'une nouvelle tentative a eu lieu : vérifier
`Idempotency-Replayed`. `true` restitue une réponse déjà enregistrée ; `false`
identifie une nouvelle opération. Après un échec confirmé, utiliser une
nouvelle clé ; après un timeout, conserver la clé pour éviter un double paiement.

## Retour de la Payment Page

Le backend fournit par défaut sa page HTTPS `/payments/return`, comme les autres
modules. Il transmet cette URL à Pay sous `callback_url`, pas sous `return_url`.
Une cible serveur Pay configurée peut la remplacer. Le checkout conserve ce
choix pour les retries, y compris les anciennes commandes sans URL sauvegardée.

Quand `payment.next_action.type=redirect`, ouvrir `payment.payment_url`.
Après retour, l'acheteur revient dans l'app qui relit `GET /v1/checkouts/{id}`
avec son JWT. La page HTML ne déduit rien des paramètres du navigateur et
n'annonce jamais un paiement réussi. Détails :
[contrat DiddiPay](../integrations/diddipay.md#retour-navigateur-et-payment-page).

## Snapshot financier

Le snapshot de commande conserve au minimum le prix des lignes, le total,
les frais de livraison, la commission et l’avantage Rewards appliqué. Tous les
montants sont XOF. Le catalogue courant ne doit jamais être relu pour
recalculer une commande existante.

## Expédition

DiddiShop envoie à DiddiSend `origin_module=diddishop`,
`payment_method=diddipay`, `prepaid_by_origin=true` et une clé stable. Le
contrat de ventilation financière DiddiSend doit être vérifié en recette
staging ; la devise est XOF et le mode d’expédition est prépayé par DiddiShop
(`prepaid_by_origin=true`).

## Événements de suivi

Les événements DiddiPay et DiddiSend sont reçus par webhook signé, dédupliqués
par l’inbox puis appliqués à la commande. L’ordre d’arrivée d’un événement
externe ne doit pas autoriser une transition illégale ; dans ce cas, l’état est
mis en attente/réconciliation et l’incident est audité.

## Paiement échoué : bouton « Réessayer » côté frontend

Quand le paiement échoue, DiddiShop annule la commande et rend le stock
(`payment_failed`). `POST /v1/checkouts/{id}/retry` répond alors `409` : il ne
sert plus que pour d'anciens checkouts dont la commande est restée en attente.

Le frontend peut quand même afficher « Réessayer » :

1. garder en mémoire l'adresse, le destinataire, le téléphone et le moyen de
   paiement saisis ;
2. au clic, revenir à l'écran de choix du moyen de paiement, champs préremplis ;
3. à la validation, appeler `POST /v1/checkouts` avec une **nouvelle**
   `Idempotency-Key`. Le panier n'est pas vidé par un checkout échoué : le stock
   est réservé de nouveau (409 si le produit n'est plus disponible) et la
   remise Rewards est recalculée.

Aucun changement backend n'est nécessaire (ticket 245).

## Commande jamais payée : expiration

Une commande `PAYMENT_PENDING` plus ancienne que `UNPAID_ORDER_EXPIRY_MINUTES` (défaut 30,
`0` = jamais) est annulée par une boucle de fond (toutes les `EXPIRY_SWEEP_INTERVAL_SECONDS`,
défaut 60, `0` coupe les boucles d'expiration) :

1. DiddiShop demande à DiddiPay d'annuler l'intent (`POST /payment-intents/{id}/cancel`) ;
2. si DiddiPay accepte (ou ne connaît plus l'intent, ou l'intent est déjà `failed`/`cancelled`),
   les commandes sont annulées, le stock est rendu, la réservation Rewards est libérée et le
   checkout passe à `payment_failed` ;
3. si le client est en train de valider (`busy`), rien n'est fait, le prochain passage réessaie ;
4. si l'intent est en fait payé (callback manqué), la commande est confirmée comme par un
   `payment.succeeded`.

L'événement `payment.cancelled` de DiddiPay a le même effet qu'un `payment.failed`.
Un paiement qui aboutit après l'annulation (`payment.succeeded` sur une commande `CANCELLED`)
n'est jamais retenu : la commande passe à `REFUND_PENDING` et la boucle de remboursement
rembourse le client ; le checkout reste `payment_failed`.

## Commande payée mais jamais confirmée par le vendeur : expiration à 24 h

Une commande `TO_CONFIRM` dont `seller_confirmation_deadline` est dépassée est annulée par la
même boucle de fond (`EXPIRY_SWEEP_INTERVAL_SECONDS`, défaut 60) : motif `seller_unresponsive`,
acteur `system`, stock rendu, remboursement demandé à DiddiPay (puis suivi par la boucle de
remboursement). Une commande déjà confirmée (`TO_PREPARE` et après) n'expire jamais. Si le
remboursement échoue, la commande reste `CANCELLED / REFUND_PENDING` et la boucle de
remboursement le redemande.

