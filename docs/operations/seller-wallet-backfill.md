# Rattrapage des portefeuilles vendeur

À lancer **une fois**, après le déploiement de la migration `0003`/`0004` et du code du portefeuille, par la
personne qui exploite le service. Jamais au démarrage. Rien n'est écrit sans `--apply`.

```text
python -m app_base.workers.backfill_seller_wallets            # simulation
python -m app_base.workers.backfill_seller_wallets --apply    # écriture
```

La commande utilise `DIDDI_SHOP_DATABASE_URL`, `DIDDI_SHOP_SELLER_COMMISSION_BPS` et
`DIDDI_SHOP_SELLER_FUNDS_HOLD_HOURS` de l'environnement : lancez-la avec les mêmes réglages que l'API.

## Lire le rapport

| Champ | Sens |
| --- | --- |
| `scanned` | commandes livrées, litigieuses ou clôturées lues |
| `credited` | commandes créditées (ou à créditer, en simulation) |
| `total_credited_minor` | ce que les vendeurs vont se voir devoir : **à relire avant `--apply`** |
| `already_credited` | déjà créditées (en direct ou par un lancement précédent) |
| `skipped` | ignorées, par raison : `never_delivered`, `refunded`, `never_paid`, `nothing_earned`, `unknown_shop`, `no_amounts_to_rebuild_snapshot`, `partially_refunded_needs_review` |
| `needs_review` | commandes partiellement remboursées : non créditées, un humain décide du montant |

## À savoir

- La commission appliquée est celle du réglage au moment du lancement, et elle est figée sur chaque commande
  (`financial.backfilled = true`). Fixez-la avant de lancer.
- Relancer est sans danger : une commande déjà créditée n'est jamais recréditée.
- Une commande avec réclamation ouverte est créditée comme les autres ; le retrait de la boutique reste
  bloqué tant que la réclamation est ouverte.
- Vérification de déploiement en attente : lancer la simulation en staging et comparer `total_credited_minor`
  à la somme attendue.
