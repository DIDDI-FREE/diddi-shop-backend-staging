# Référence de configuration

**Source :** `app_base/core/settings.py` et `.env.example`.

Les valeurs sensibles sont injectées par le secret manager ou Compose hors
Git. Les exemples ci-dessous décrivent des noms de variables, pas des secrets.

## Groupes

| Groupe | Variables principales | Finalité |
| --- | --- | --- |
| Runtime | `DIDDI_SHOP_ENVIRONMENT`, `DIDDI_SHOP_APP_NAME` | environnement et identité |
| Données | `DIDDI_SHOP_DATABASE_URL`, `DIDDI_SHOP_REDIS_URL` | PostgreSQL et Redis |
| DiddiFreeID | `DIDDI_SHOP_DIDDIFREEID_*` | JWKS et token service |
| Cibles S2S | `DIDDI_SHOP_SERVICE_CLIENT_IDS`, `DIDDI_SHOP_SERVICE_CLIENT_SECRETS` | un client par service |
| DiddiSend S2S explicite | `DIDDISEND_CLIENT_ID`, `DIDDISEND_CLIENT_SECRET`, `DIDDISEND_AUDIENCE`, `DIDDISEND_ORIGIN_SERVICE`, `DIDDISEND_SERVICE_USER_ID`, `DIDDISEND_SENDER_PHONE`, `DIDDISEND_SENDER_EMAIL` | client, audience, origine, identité et coordonnées du sender technique |
| Intégrations | `DIDDI_SHOP_DIDDIPAY_BASE_URL`, `DIDDI_SHOP_DIDDISEND_BASE_URL`, etc. | bases HTTPS |
| Webhooks | `DIDDI_SHOP_DIDDIPAY_WEBHOOK_SECRET`, `DIDDI_SHOP_DIDDISEND_WEBHOOK_SECRET` | signatures entrantes |
| Retour paiement | `DIDDI_SHOP_DIDDIPAY_RETURN_URL`, `DIDDI_SHOP_DIDDIPAY_RETURN_TARGET` | retour navigateur, pas un webhook |
| V1 finance | `DIDDI_SHOP_SELLER_RELEASE_ENABLED=false` | interdit la release V1 |
| Travail de fond | `DIDDI_SHOP_UNPAID_ORDER_EXPIRY_MINUTES` (30, 0 = jamais), `DIDDI_SHOP_EXPIRY_SWEEP_INTERVAL_SECONDS` (60, 0 coupe les expirations), `DIDDI_SHOP_REFUND_RECONCILIATION_INTERVAL_SECONDS` (60, 0 coupe), `DIDDI_SHOP_REWARDS_FACTS_INTERVAL_SECONDS` (5, 0 coupe), `DIDDI_SHOP_REWARDS_FACTS_RETENTION_DAYS` (14) | boucles lancées au démarrage, hors `development` |
| Commission | `DIDDI_SHOP_SELLER_COMMISSION_BPS` (1000 = 10 %, 0 à 10000) | prélevée sur les articles seuls, figée sur chaque commande à sa création |
| Retenue des gains | `DIDDI_SHOP_SELLER_FUNDS_HOLD_HOURS` (0 = retirable dès la livraison, V1 ; N = `pending` N heures, V2) | délai avant que le gain d'une commande livrée soit retirable |
| Bonus Rewards | `DIDDI_SHOP_REWARDS_ACTIONS_INTERVAL_SECONDS` (60, 0 coupe) | boucle qui demande à Rewards les bonus restant à créditer (reprise après un échec) |
| Libération des gains | `DIDDI_SHOP_WALLET_FUNDS_RELEASE_INTERVAL_SECONDS` (60, 0 coupe) | boucle qui passe les gains retenus de `pending` à `available` une fois le délai écoulé |
| Retraits vendeur | `DIDDI_SHOP_SELLER_MIN_WITHDRAWAL_XOF` (5000), `DIDDI_SHOP_SELLER_WITHDRAWAL_FEE_XOF` (0), `DIDDI_SHOP_SELLER_WITHDRAWAL_QUOTE_TTL_SECONDS` (900), `DIDDI_SHOP_WITHDRAWAL_RECONCILIATION_INTERVAL_SECONDS` (60, 0 coupe la relecture) | frais et minimum propres à Shop ; relecture des payouts DiddiPay |
| DiddiObserve | `OTEL_*`, `DEPLOYMENT_ID`, `DIDDI_COMPONENT` | OTLP et ressource telemetry |

## Paramètres du portefeuille et des boucles : `shop-wallet.env`

Le fichier `shop-wallet.env` (à la racine du dépôt, **sans aucun secret**) liste, avec leur valeur par défaut et un commentaire,
tous les paramètres du portefeuille vendeur, des boucles de fond et des expirations. Dans Portainer : Stacks, la stack
`diddishop`, Environment variables, « Load variables from .env file », puis redéployer (c'est vous qui le faites). Sans ce
fichier, la stack se comporte pareil : chaque valeur a la même par défaut dans `docker-compose.yml`.
`tests/test_deploy_env.py` garde le fichier vrai : chaque variable est un vrai réglage, avec sa valeur par défaut, et est
bien transmise au conteneur par `docker-compose.yml`.

## Retour navigateur DiddiPay

Le retour paiement par défaut est
`https://diddishop-backend.diddifree.com/payments/return`. Cette valeur non sensible
est intégrée aux settings et aux deux Compose ; aucune variable supplémentaire
n'est obligatoire pour la choisir. Une valeur explicitement vide peut désactiver
ce défaut. Le target, vide par défaut, prend priorité quand il est renseigné et
doit être enregistré chez DiddiPay. Détails, validation, priorité des snapshots
et restrictions Pay : [intégration DiddiPay](../integrations/diddipay.md).

## Clients S2S

`SERVICE_CLIENT_IDS` et `SERVICE_CLIENT_SECRETS` sont des maps JSON. Chaque
cible possède son propre client : `diddipay`, `diddisend`, `diddifiles`,
`diddirewards`, `diddicomms` et `diddisupport`. Il n’existe pas de fallback
staging vers `service_client_id` unique.

Les variables `DIDDISEND_*` explicites sont des alias staging pour le client
`diddishop-staging-diddisend`. Elles peuvent remplacer l’entrée `diddisend`
de la map, mais ne doivent pas être utilisées pour les autres cibles. Le
`DIDDISEND_SERVICE_USER_ID` doit être un UUID technique autorisé par DiddiSend.

Les tokens sont demandés avec `client_credentials`, audience de la cible et
scopes dédiés. Le token court est mis en cache jusqu’à expiration ; les
secrets ne sont jamais consignés.

## Sécurité d’environnement

En environnement non développement, l’application refuse :

- une base externe absente ou non HTTPS ;
- un client ou secret S2S manquant ;
- le téléphone sender DiddiSend manquant (`DIDDISEND_SENDER_PHONE`) ; l’email
  sender est facultatif et peut être généré techniquement ;
- un endpoint OTLP ou credential manquant lorsque les logs sont activés.

Le Compose local est explicitement en `development` et utilise des valeurs
locales non sensibles.

## DiddiObserve

Le transport est OTLP HTTP/protobuf. Les endpoints complets se terminent par
`/v1/logs` et `/v1/traces`. Le header `OTEL_EXPORTER_OTLP_HEADERS` contient
uniquement le credential Basic dédié à l’observabilité ; il ne faut pas y
mettre un token métier ou un client DiddiFreeID.
