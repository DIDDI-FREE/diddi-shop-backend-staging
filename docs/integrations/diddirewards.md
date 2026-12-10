# Intégration DiddiRewards

DiddiRewards reste propriétaire des campagnes, benefits, budget et ledger.
DiddiShop conserve uniquement la décision et le snapshot nécessaires à la
commande.

## Parcours

```text
checkout -> quote
         -> reserve
paiement confirmé -> confirm/consume
annulation/retour -> release ou correct selon le contrat
```

Le checkout ne choisit pas automatiquement une campagne globale :
`rewards_campaign_id` doit être explicite lorsqu’un avantage est demandé.
Toutes les valeurs sont XOF et les opérations mutantes portent une clé stable.

Les routes dédiées DiddiShop `quote`, `reserve`, `confirm`, `release` et
`correct` sont derrière l’adaptateur. Le client Shop, les scopes, la campagne
publiée, le budget et la ventilation `professional_payout_minor` restent à
valider en staging.

## Faits signalés à Rewards

Shop signale ce qui s'est passé, jamais une campagne ni un bonus (protocole de coord, ticket 068) :

| Fait | Quand | Champs propres |
| --- | --- | --- |
| `order.paid` | commande livrée (argent reçu en ligne) | `amount_minor` avant remise, `discount_minor`, `payment_method=online`, `professional_id` (propriétaire de la boutique), `rewards_reservation_id` |
| `order.refunded` | argent rendu pour une commande déjà signalée payée | `refunded_amount_minor`, `full` |
| `order.cancelled` | commande annulée avant paiement | aucun |

`fact_id` = `diddishop:<type>:<order_id>` (suffixé du remboursement si partiel), aussi `Idempotency-Key`.
Les faits attendent dans `rewards_fact_outbox` ; une boucle les envoie. Rewards indisponible ou scope
manquant : réessai, rien n'est perdu. Refus 4xx : `failed`, log `rewards.fact.refused`. Livrés, ils sont
purgés après `DIDDI_SHOP_REWARDS_FACTS_RETENTION_DAYS` jours.

Côté Rewards et DiddiFreeID : connaître le service `diddishop` (ticket 320, sans réponse) et donner au client Shop
le scope `diddirewards:facts:report` (ticket 321 : fait en staging).

Les `actions` `credit_professional` de la réponse sont créditées dans le portefeuille vendeur (une ligne
`rewards_bonus`), puis confirmées à Rewards avec l'id de la ligne ; une boucle relit les actions restantes
(`GET .../actions?status=pending`, 60 s). Voir D-097.
