# S25-B — Journal d’implémentation

## Réalisé

- Ajout de `PATCH /v1/shops/{shop_id}`.
- Ajout de `UpdateShopRequest` avec validation partielle et géographique.
- Ajout de `ShopService.update` avec contrôle du propriétaire.
- Tests de modification, d’autorisation et de validation.
- Documentation de la route dans les contrats API et MkDocs.

## Déploiement

Commit et push à effectuer après les vérifications locales. Aucun déploiement
Portainer n’est effectué par l’agent.
