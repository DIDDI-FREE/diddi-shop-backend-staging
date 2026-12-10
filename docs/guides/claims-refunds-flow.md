# Parcours annulation, retour, réclamation et remboursement

Le domaine local décide de l’éligibilité ; DiddiPay exécute le remboursement
technique ; DiddiSend fournit l’état logistique. La décision locale et le
résultat financier sont donc deux étapes distinctes.

## Annulation

`POST /v1/claims/orders/{order_id}/cancel` enregistre la raison puis demande
la transition autorisée. Avant la prise en charge, DiddiShop peut annuler la
livraison si DiddiSend l’autorise et demander le refund avec la clé
`shop:refund:{order_id}:cancellation`.

Un timeout ne prouve pas que le refund a échoué. Il faut d’abord relire
DiddiPay avec la référence connue et réutiliser la même clé si le contrat le
permet.

## Réclamation

1. L’acheteur ouvre la réclamation avec une raison.
2. DiddiShop vérifie la fenêtre et l’absence de réclamation ouverte concurrente.
3. Support ou backoffice décide `buyer`, `seller`, `partial` ou `rejected`.
4. Une décision avec montant positif déclenche un refund idempotent.
5. La commande devient `DISPUTED`, puis `CLOSED` après traitement.

Le montant de remboursement est un entier XOF et ne peut pas être négatif. La
réclamation ne modifie pas la commande ou le catalogue sans use case explicite.

## Retour

Un retour opérationnel est signalé par DiddiSend (`delivery.returned`) puis
projeté localement en `RETURNED`. La restitution du stock et le remboursement
doivent être idempotents et audités séparément.

## Fin d'un remboursement (`REFUND_PENDING` vers `REFUNDED`)

DiddiPay envoie le résultat d'un remboursement à la cible de callback du module qui possède
l'intent : `diddipay.refund.succeeded.v1`, `diddipay.refund.failed.v1` et
`diddipay.refund.unknown.v1` (même enveloppe signée que `payment.succeeded`). Ces noms sont ceux de
DiddiPay (tickets 278 et 279) : `payment.refunded` n'est jamais envoyé par DiddiPay.

1. si la réponse de `POST /payment-intents/{id}/refunds` a le statut `succeeded`,
   la commande passe tout de suite à `REFUNDED` (ou `PARTIALLY_REFUNDED`) ;
2. sinon le callback `diddipay.refund.succeeded.v1` règle la commande en quelques secondes. Le
   remboursement est reconnu par son `refund_id`, ou, avant que Shop ne l'ait enregistré, par le
   montant demandé sur une commande en attente ; en cas d'ambiguïté Shop ne devine pas et laisse la
   boucle ci-dessous trancher. `...failed.v1` laisse la commande en `REFUND_PENDING`, la marque
   (`metadata.refund_failed`) et journalise `refund.failed` pour le support ; `...unknown.v1` est
   ignoré (un résultat final suit) ;
3. dans tous les cas une boucle de fond relit chaque minute l'intent DiddiPay
   (`GET /payment-intents/{id}`) : quand `refunded_amount` couvre le montant
   demandé, la commande est réglée, et la réclamation liée passe à
   `refund_status=succeeded`. Elle rattrape un callback perdu ou ambigu ;
4. une commande restée en `REFUND_PENDING` sans demande de remboursement envoyée
   (échec juste après l'annulation) est redemandée avec la même clé d'idempotence.

Réglage : `REFUND_RECONCILIATION_INTERVAL_SECONDS` (défaut 60, `0` désactive la
boucle). Régler un remboursement deux fois (callback puis boucle) est sans effet : le traitement
est idempotent.

## V1 et V2

La V1 ne séquestre pas les fonds et ne déclenche pas de release vendeur. Une
décision de réclamation ne doit donc jamais appeler un payout marketplace.
