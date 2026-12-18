# DiddiShop — décisions d’architecture

Les décisions existantes sont conservées ici avant le démarrage de la boucle
d’implémentation. Une décision ne sera jamais modifiée silencieusement ; une
nouvelle décision la remplacera explicitement si nécessaire.

### D-001 — Monolithe modulaire Clean Architecture
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0
- Décision : DiddiShop démarre comme un monolithe modulaire organisé en domain, application, infrastructure et présentation.
- Pourquoi : réduire le coût opérationnel du MVP tout en conservant des frontières extractibles.
- Alternatives écartées : microservices séparés dès le premier déploiement.
- Source : Plan / `ARCHITECTURE_SKELETON.md`
- Impact : tous les modules.

### D-002 — DiddiSend est l’unique frontière d’expédition
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0
- Décision : DiddiShop appelle uniquement DiddiSend pour devis, création, suivi et annulation de livraison.
- Pourquoi : DiddiShop ne possède ni flotte, ni coursier, ni orchestration logistique.
- Alternatives écartées : appel direct à un service de flotte ou à un autre module logistique.
- Source : Utilisateur / Plan
- Impact : checkout, orders, intégration DiddiSend.

### D-003 — DiddiPay reste propriétaire du paiement et de la comptabilité
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0
- Décision : DiddiShop conserve les références, snapshots et statuts synchronisés, mais ne stocke pas les données de carte et ne recalcule pas la comptabilité DiddiPay.
- Pourquoi : séparer la décision métier de la tenue financière.
- Alternatives écartées : wallet ou ledger financier local dans DiddiShop.
- Source : Plan / spécification MVP §2, §6
- Impact : checkout, finance, claims.

### D-004 — Commande et paiement sont deux axes séparés
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0
- Décision : conserver `fulfillment_status` et `payment_status` séparément.
- Pourquoi : une livraison, un remboursement et une release ne doivent pas réécrire le même historique.
- Alternatives écartées : statut unique de commande.
- Source : Spécification MVP §3
- Impact : orders, webhooks, claims, finance.

### D-005 — Montants entiers en XAF et snapshots financiers
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0
- Décision : tous les montants métier sont des entiers CFA et les prix, frais, commission et paramètres sont figés à la validation.
- Pourquoi : éviter les recalculs divergents et les erreurs d’arrondi.
- Alternatives écartées : recalcul à partir du catalogue courant ; montants flottants.
- Source : Spécification MVP §2 et §6
- Impact : catalog, checkout, orders, finance.

### D-006 — Stock non réservé dans le panier
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0
- Décision : le stock est décrémenté atomiquement au checkout et restitué au maximum une fois.
- Pourquoi : simplifier le MVP et concentrer la concurrence sur une transaction de validation.
- Alternatives écartées : réservation temporaire dans le panier.
- Source : Spécification MVP §1.3
- Impact : cart, checkout, catalog.

### D-007 — Outbox/inbox et idempotence obligatoires
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0
- Décision : les changements métier et événements sortants sont transactionnels ; les événements entrants sont dédupliqués par consommateur et `event_id`.
- Pourquoi : les services externes et workers sont au minimum at-least-once.
- Alternatives écartées : appels synchrones sans journalisation ; déduplication en mémoire.
- Source : Spécification MVP §4 et §5
- Impact : tous les modules transactionnels et workers.

### D-008 — Rewards/campagnes restent la propriété de DiddiRewards
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0
- Décision : DiddiShop consomme quote/reserve/consume/release et projette les campagnes utiles ; il ne possède ni budget, ni ledger, ni moteur de campagne.
- Pourquoi : éviter un deuxième moteur Rewards dans le marketplace.
- Alternatives écartées : promotions et coupons locaux dans DiddiShop.
- Source : Plan §2 et `INTEGRATION_MAP.md`
- Impact : checkout, order snapshots, rewards, campaigns.

### D-009 — Support et backoffice passent par des use cases audités
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0
- Décision : Support et DiddiBackoffice n’écrivent jamais directement dans les tables DiddiShop ; ils appellent des routes/use cases idempotents avec acteur, motif et corrélation.
- Pourquoi : préserver les invariants et l’audit.
- Alternatives écartées : accès direct à la base ou mutation ad hoc.
- Source : Plan §P6, §P7 et `CAPABILITY-MAP.md`
- Impact : claims, orders, admin, audit.

### D-010 — Contrats externes non confirmés derrière des ports
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0
- Décision : implémenter les ports et faux adaptateurs testés tant que les contrats DiddiPay, DiddiSend, DiddiFiles et DiddiFreeID ne sont pas confirmés.
- Pourquoi : continuer sans inventer un contrat financier ou S2S irréversible.
- Alternatives écartées : intégrer directement des routes supposées.
- Source : Plan §9 / Mission §5
- Impact : integrations, checkout, delivery, finance, security.

### D-011 — Release vendeur derrière un port abstrait
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0 → P6-D
- Décision : implémenter `SellerReleasePort` et un faux adaptateur testé ; conserver `RELEASE_PENDING` tant que le contrat marketplace DiddiPay n’est pas confirmé.
- Pourquoi : avancer sur les invariants et la finance métier sans inventer une opération de transfert d’argent.
- Alternatives écartées : bloquer toute la phase finance ; appeler le payout DiddiPay comme s’il s’agissait d’une release marketplace.
- Source : Agent, à valider / réponse utilisateur Q1
- Impact : finance, claims, orders, intégration DiddiPay.

### D-012 — Adaptateur DiddiSend calqué sur DiddiFood
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0 → P2-B / P5-B
- Décision : DiddiShop utilisera un `DeliveryGateway`/`DiddiSendAdapter` avec credential S2S, `X-Origin-Service`, `X-User-ID`, `Idempotency-Key`, `origin_module=diddishop`, `order_reference` et breakdown financier figé.
- Pourquoi : reprendre le contrat d’intégration réellement utilisé par DiddiFood, sans coupler DiddiShop aux détails internes de flotte.
- Alternatives écartées : créer un client DiddiGo ; envoyer uniquement un `order_id` sans payload métier ; faire payer DiddiSend une seconde fois.
- Source : Utilisateur / inspection de `diddi-food/app/modules/delivery/infra/diddisend_adapter.py`
- Impact : checkout, orders, delivery adapter, finance.

### D-013 — PostgreSQL et Redis
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0 → P1-B / P1-C
- Décision : utiliser PostgreSQL pour les agrégats et transactions, Redis pour outbox/inbox, verrous et workers.
- Pourquoi : répondre au plan de production et gérer les traitements at-least-once.
- Alternatives écartées : SQLite de production ; PostgreSQL seul en polling pour le MVP.
- Source : Utilisateur
- Impact : platform-runtime, persistence, workers, idempotence.

### D-014 — Scopes S2S dédiés par service
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0 → P2-A / P2-B / P2-C
- Décision : utiliser des clients et scopes DiddiFreeID distincts pour chaque service appelé par DiddiShop.
- Pourquoi : appliquer le modèle des autres modules métier et limiter le blast radius d’un credential.
- Alternatives écartées : clé globale partagée ; fallback permanent legacy.
- Source : Utilisateur
- Impact : auth, integrations, configuration, déploiement.

### D-015 — Initialisation du dépôt Git
- Date : 2026-11-24
- Phase / sous-lot : PHASE 0
- Décision : initialiser le dépôt local, créer `main`, ajouter le remote GitHub fourni et pousser l’état initial.
- Pourquoi : permettre les commits dédiés exigés par la mission.
- Alternatives écartées : continuer sans historique ; utiliser un remote différent.
- Source : Utilisateur
- Impact : suivi, commits, livraison.

### D-016 — DiddiSend possède la validation opérationnelle de livraison
- Date : 2026-11-24
- Phase / sous-lot : suite d’implémentation — cadrage staging
- Décision : DiddiShop ne dépend pas de DiddiMap. DiddiSend reçoit les adresses de retrait et de destination, applique ses propres règles de validation opérationnelle et reste propriétaire de l’expédition.
- Pourquoi : éviter une dépendance supplémentaire et conserver une seule frontière logistique pour le marketplace.
- Alternatives écartées : ajouter DiddiMap au checkout ; géocoder ou valider localement dans DiddiShop.
- Source : Utilisateur
- Impact : configuration, checkout, intégration DiddiSend, documentation des contrats.

### D-017 — Séquestration et release vendeur reportées en V2
- Date : 2026-11-24
- Phase / sous-lot : suite d’implémentation — cadrage MVP/V2
- Décision : le MVP V1 ne séquestre pas les fonds et ne déclenche aucune release vendeur. DiddiPay couvre le paiement client, les annulations et les remboursements. La séquestration marketplace, l’éligibilité après délai et la release vendeur sont reportées en V2.
- Pourquoi : réduire le périmètre financier du MVP et éviter d’activer un flux marketplace tant que son contrat DiddiPay n’est pas formellement disponible.
- Alternatives écartées : utiliser le payout générique comme release ; conserver une release simulée en production ; bloquer le checkout en attendant la V2.
- Source : Utilisateur
- Impact : finance, commandes, DiddiPay, scopes S2S, backoffice, documentation MVP/V2.

### D-018 — Tokens S2S dynamiques par service cible
- Date : 2026-11-24
- Phase / sous-lot : S9-A — authentification sortante DiddiFreeID
- Décision : chaque cible externe utilise un `client_id` et un `client_secret` DiddiFreeID distincts ; DiddiShop obtient un token via `client_credentials`, avec l’audience et les scopes de la cible, puis le met en cache jusqu’à expiration.
- Pourquoi : respecter l’isolation des scopes et éviter les tokens statiques partagés entre services.
- Alternatives écartées : un `service_client_id` global ; tokens statiques en staging/production ; transmettre les scopes uniquement dans un header sans les porter dans le JWT.
- Source : Utilisateur et contrat `SERVICE_TOKEN_CONTRACT.md`
- Impact : settings, registre d’intégrations, DiddiFreeID, tous les adaptateurs S2S, déploiement secret manager.

### D-019 — DiddiComms conversation distincte des notifications
- Date : 2026-11-24
- Phase / sous-lot : S10-A — correction du contrat DiddiComms
- Décision : DiddiShop utilise la route DiddiComms uniquement pour ouvrir ou retrouver une conversation rattachée à une tâche métier. L’appel ne contient aucun body JSON et ne déclenche pas de SMS, WhatsApp ou notification.
- Pourquoi : l’OpenAPI staging vérifiée indique que la route reçoit `owner_service`, `task_type` et `task_id` dans l’URL et ne publie pas de contrat d’envoi événementiel.
- Alternatives écartées : conserver `create_task` avec payload JSON ; déduire un envoi à partir d’un événement Shop ; traiter `Idempotency-Key` comme une garantie de livraison par canal.
- Source : équipe DiddiComms / OpenAPI staging
- Impact : intégration DiddiComms, module communication, scopes S2S à confirmer, documentation des événements.

### D-020 — Devise unique XOF pour DiddiFree
- Date : 2026-11-24
- Phase / sous-lot : S11-A — alignement DiddiRewards
- Décision : tous les montants et contrats financiers DiddiShop utilisent exclusivement XOF. Aucune conversion XAF/XOF ne doit être ajoutée, même si une ancienne documentation ou une instruction ultérieure mentionne XAF.
- Pourquoi : DiddiRewards et les contrats interservices DiddiFree sont exprimés en XOF ; une conversion implicite créerait une incohérence financière non traçable.
- Alternatives écartées : conserver XAF côté Shop ; convertir automatiquement entre XAF et XOF ; accepter une devise variable par intégration.
- Source : Utilisateur
- Impact : catalogue, checkout, commandes, DiddiPay, DiddiSend, DiddiRewards, tests et documentation.
- Remplace : D-005 pour la devise.

## Décisions agent à valider

Les décisions agent à valider sont conservées explicitement dans cette section.

### D-021 — DiddiObserve hors S2S métier
- Date : 2026-11-24
- Phase / sous-lot : S12-A à S12-C
- Décision : utiliser exclusivement OTLP HTTP/protobuf avec le Basic credential dédié fourni hors Git ; ne pas provisionner ni réutiliser de client/scope DiddiFreeID pour DiddiObserve.
- Pourquoi : la remise plateforme confirme une authentification d’observabilité dédiée et précise qu’aucun scope OAuth/S2S métier n’est requis.
- Alternatives écartées : réutiliser le client `diddiobserve` dans la map S2S ; envoyer du JSON applicatif ; committer le secret d’onboarding.
- Source : Utilisateur / remise DiddiShop du 2026-11-24
- Impact : settings, telemetry, intégration DiddiObserve, Compose, déploiement.

### D-022 — Scrape Prometheus différé
- Date : 2026-11-24
- Phase / sous-lot : S12-D
- Décision : ne pas activer le scrape DiddiShop tant que la plateforme n’a pas fourni et vérifié URLs, ports, chemins et `METRICS_BEARER_TOKEN` dédié.
- Pourquoi : la remise indique explicitement que les cinq scrapes existants sont UP mais que le scrape DiddiShop reste désactivé en attente des informations producteur.
- Alternatives écartées : exposer un scrape sans token ; réutiliser l’authentification OTLP ; déclarer la conformité à partir des seuls signaux synthétiques centraux.
- Source : Utilisateur / remise DiddiShop du 2026-11-24
- Impact : observabilité, déploiement, plateforme, recette staging.

### D-023 — Portail documentaire statique séparé
- Date : 2026-11-25
- Phase / sous-lot : S14 — publication documentaire
- Décision : publier la documentation MkDocs dans un conteneur Nginx statique séparé de l’API, activé explicitement en staging par `DOCS_PUBLIC_ENABLED=true` et exposé derrière un Proxy Host HTTPS.
- Pourquoi : le frontend doit accéder à une URL publique stable sans dépendre du dépôt Git ou du poste de développement ; la documentation ne doit exposer ni secrets ni données métier.
- Alternatives écartées : servir les fichiers depuis GitHub ; monter le dossier local dans l’API ; rendre le portail public par défaut en production.
- Source : Agent, à valider
- Impact : Dockerfile.docs, Compose docs, Nginx Proxy Manager, MkDocs, DNS/TLS staging.

### D-024 — Stack Portainer unifiée pour l’API et MkDocs
- Date : 2026-11-25
- Phase / sous-lot : S15-A — alignement de l’infrastructure documentaire DiddiGo
- Décision : fournir `docker-compose.portainer.yml` avec les services API et docs dans la même stack, construits depuis le même checkout Git. Le portail MkDocs est activé explicitement en staging par `DOCS_PUBLIC_ENABLED=true` et reste accessible à Nginx Proxy Manager par un port hôte configurable lorsque le réseau Docker partagé n’est pas disponible.
- Pourquoi : reproduire le modèle DiddiGo observé et garantir que l’URL publique documente la même révision que l’API déployée.
- Alternatives écartées : déployer MkDocs dans une stack indépendante non synchronisée ; servir les Markdown depuis Git ou le poste du développeur ; imposer un réseau Docker NPM indisponible.
- Source : DiddiGo `docker-compose.portainer.yml` et `docs/configuration/DOCUMENTATION_PORTAL.md` ; Agent, à valider
- Impact : Portainer, Docker Compose, MkDocs, Nginx Proxy Manager, DNS/TLS staging.

### D-025 — Environnement Portainer séparé des secrets versionnés
- Date : 2026-11-25
- Phase / sous-lot : S15-D — variables de déploiement Portainer
- Décision : fournir `portainer.env.example` versionné avec les URLs staging et la forme des variables, tandis que `portainer.env` opérationnel reste ignoré par Git et chargé dans Portainer après remplacement des secrets provisionnés.
- Pourquoi : donner un fichier directement exploitable sans publier les mots de passe PostgreSQL, secrets clients DiddiFreeID, signatures webhook ou credential OTEL.
- Alternatives écartées : committer des secrets réels ; inventer des credentials ; laisser Portainer déduire des variables non déclarées par Compose.
- Source : Agent, à valider
- Impact : Portainer, Docker Compose, DiddiFreeID, DiddiPay, DiddiSend, DiddiObserve.

### D-026 — Documentation dans la stack Compose principale
- Date : 2026-11-26
- Phase / sous-lot : S15-E — alignement de la stack réellement déployée
- Décision : inclure le service `docs` directement dans `docker-compose.yml`, en plus du fichier Portainer dédié, afin que le déploiement Compose par défaut de DiddiShop publie aussi MkDocs dans la même stack que l’API.
- Pourquoi : éviter qu’un déploiement Portainer sélectionnant le fichier Compose principal oublie le portail documentaire ; conserver l’URL frontend découplée du Git et du poste local.
- Alternatives écartées : dépendre uniquement du fichier `docker-compose.portainer.yml` ; laisser Portainer déployer une stack API sans documentation.
- Source : Utilisateur, à valider
- Impact : Docker Compose, Portainer, MkDocs, Nginx Proxy Manager, frontend.

### D-027 — Surface frontend V1 et contrats de réponse stables
- Date : 2026-11-26
- Phase / sous-lot : S16 — complétion du parcours frontend MVP
- Décision : exposer les listes catalogue/boutique, les espaces vendeur, la suppression de ligne panier, les listes de commandes, le parcours photo DiddiFiles et un checkout contenant une section `payment` normalisée ; les erreurs exposent un code stable indépendant du texte.
- Pourquoi : le MVP doit être utilisable par l’application sans connaître des identifiants préalables ni interpréter des messages libres.
- Alternatives écartées : laisser le frontend composer des lectures unitaires ; renvoyer les dataclasses internes ; transmettre la réponse DiddiPay complète ; piloter les erreurs par le texte.
- Source : Utilisateur, à valider
- Impact : catalog, shops, cart, checkout, orders, DiddiFiles, OpenAPI et frontend.

### D-028 — Allow-list CORS frontend
- Date : 2026-11-26
- Phase / sous-lot : S17-A
- Décision : autoriser les origines HTTP/HTTPS des sous-domaines `*.diddifree.com`
  et `localhost` avec port optionnel ; autoriser méthodes et headers frontend,
  dont `Authorization`, sans credentials navigateur.
- Pourquoi : le frontend est servi depuis une origine distincte et doit pouvoir
  exécuter les appels API navigateur ; une allow-list est préférable à `*`.
- Alternatives écartées : `allow_origins=["*"]` ; autoriser toutes les origines ;
  activer les cookies cross-site.
- Source : Utilisateur | Agent
- Impact : `app_base/main.py`, tests HTTP, documentation API et déploiement.

### D-029 — Contrats frontend et catégories V1
- Date : 2026-11-26
- Phase / sous-lot : S18-A/B — contrats de réponse et documentation
- Décision : publier des schémas OpenAPI explicites pour les ressources frontend
  et fournir `GET /v1/catalog/categories` avec des codes stables (`fashion`,
  `beauty`, `home`, `electronics`, `food`, `books`, `sports`, `services`,
  `other`). Les valeurs restent acceptées comme texte pour compatibilité, mais
  le frontend utilise les codes de cette liste.
- Pourquoi : l’application doit pouvoir construire ses écrans sans deviner la
  forme des réponses ni maintenir une taxonomie divergente.
- Alternatives écartées : laisser OpenAPI sans schémas ; inventer des catégories
  côté frontend ; rendre la catégorie obligatoire avant migration des données.
- Source : Utilisateur | Agent, à valider
- Impact : catalogue, OpenAPI, MkDocs, frontend, tests de contrat.

### D-030 — Confirmation DiddiFiles médiée par DiddiShop
- Date : 2026-11-26
- Phase / sous-lot : S18-C — contrat médias
- Décision : après l’upload PUT de l’application vers l’URL signée, l’application
  appelle la route d’attachement DiddiShop ; DiddiShop confirme le fichier auprès
  de DiddiFiles, valide son usage produit, puis rattache le fichier au produit.
- Pourquoi : centraliser l’autorisation métier et empêcher un rattachement d’un
  fichier non confirmé ou destiné à un autre module.
- Alternatives écartées : laisser l’application confirmer directement puis
  considérer le fichier comme rattaché ; accepter uniquement un `file_id` sans
  contrôle de statut/purpose.
- Source : Contrat DiddiFiles staging vérifié le 2026-11-26 | Agent, à valider
- Impact : catalogue, DiddiFiles, frontend, sécurité S2S.

### D-031 — Déclenchement DiddiSend par DiddiShop après signal vendeur
- Date : 2026-11-26
- Phase / sous-lot : S19-A — orchestration prête à expédier
- Décision : l’application vendeur appelle uniquement
  `POST /v1/orders/{order_id}/ready`. DiddiShop valide la transition vers
  `READY_FOR_PICKUP`, appelle immédiatement DiddiSend avec la clé
  `shop:create-delivery:{order_id}:1` et persiste la projection de livraison.
- Pourquoi : reproduire le parcours DiddiFood et garder l’autorité de la
  création d’expédition, de l’idempotence et de l’intégration S2S dans le
  backend DiddiShop.
- Alternatives écartées : laisser le frontend appeler DiddiSend ; créer la
  livraison avant la transition locale ; exiger un second clic opérationnel.
- Source : Utilisateur | Agent, à valider
- Impact : commandes, DiddiSend, projection livraison, API vendeur, MkDocs.

### D-032 — Transparence de couverture documentaire
- Date : 2026-11-26
- Phase / sous-lot : S20-A/B/C — audit MkDocs API et protocoles
- Décision : MkDocs doit distinguer l’inventaire exhaustif des routes de la
  complétude de leurs schémas. Les routes sans modèle de réponse explicite sont
  marquées `à typer`. L’absence de WebSocket est documentée ; REST/JSON,
  webhooks, S2S et OTLP sont les seuls protocoles annoncés.
- Pourquoi : éviter que la présence d’une route dans OpenAPI soit interprétée
  comme un contrat frontend complet.
- Alternatives écartées : déclarer tous les contrats complets sur la base de
  réponses génériques ; laisser le frontend déduire les valeurs ; annoncer un
  WebSocket non implémenté.
- Source : Utilisateur | Agent, à valider
- Impact : MkDocs, OpenAPI, frontend, intégrations et backlog de contrats.

### D-033 — Référence route par route
- Date : 2026-11-26
- Phase / sous-lot : S21-A/B/C — documentation opérationnelle API
- Décision : chaque route métier doit avoir dans MkDocs sa méthode, son niveau
  d’authentification, ses paramètres, contraintes, payload, réponse, erreurs,
  valeurs et limites. Une garantie absente du code est marquée `à compléter`
  ou `à corriger`, jamais présentée comme disponible.
- Pourquoi : l’OpenAPI peut confirmer la présence d’une route sans expliquer
  suffisamment son comportement à une équipe frontend ou à un intégrateur S2S.
- Alternatives écartées : renvoyer uniquement vers `openapi.json` ; documenter
  seulement les happy paths ; masquer les protections d’acteur manquantes.
- Source : Utilisateur | Agent, à valider
- Impact : MkDocs, frontend, backend, sécurité, intégrations et recette staging.

### D-034 — Complétion des contrats transactionnels frontend V1
- Date : 2026-11-26
- Phase / sous-lot : S22-A/B/C
- Décision : implémenter dans l’API les contrats manquants plutôt que les
  laisser uniquement dans MkDocs : panier enrichi, devis checkout, lecture et
  reprise de paiement, lignes de commande, projection DiddiSend détaillée,
  erreurs d’annulation et transitions produit pause/retrait.
- Pourquoi : le frontend doit pouvoir exécuter le parcours MVP avec des
  réponses typées et des règles déterministes, sans calculer les montants ni
  inventer les statuts.
- Alternatives écartées : documenter les trous sans code ; laisser le
  frontend calculer les frais ; exposer des réponses internes non typées.
- Source : Utilisateur | Agent, à valider
- Impact : panier, checkout, DiddiPay, commandes, DiddiSend, claims, catalogue,
  OpenAPI, MkDocs et tests.

### D-035 — Idempotence des créations et reprises de paiement
- Date : 2026-11-26
- Phase / sous-lot : S22-B
- Décision : `POST /v1/checkouts` mémorise la réponse par
  `Idempotency-Key` et empreinte du client + corps ; une clé réutilisée avec un
  autre corps renvoie un conflit. `/retry` applique la même règle dans un
  périmètre séparé et n’accepte qu’un checkout `payment_failed`.
- Pourquoi : empêcher la création de plusieurs commandes ou PaymentIntents
  lors d’un timeout réseau ou d’un double clic.
- Alternatives écartées : compter uniquement sur le frontend ; réutiliser une
  clé de création pour une reprise ; ignorer le corps original.
- Source : Agent, à valider
- Impact : checkout, idempotence SQL/Redis, DiddiPay, OpenAPI et frontend.

### D-036 — Contrat paiement frontend V1
- Date : 2026-11-26
- Phase / sous-lot : S23-B
- Décision : le frontend choisit `wave`, `mtn_momo` ou `orange_money`, avec
  `wave` par défaut. Une `return_url` facultative est acceptée uniquement vers
  `diddifree.com` ou `localhost`. La réponse expose seulement les champs
  DiddiPay nécessaires : identifiant, montant XOF, statut, moyen et expiration.
- Pourquoi : rendre le parcours mobile money déterministe sans exposer de
  token, secret ou URL de redirection arbitraire.
- Alternatives écartées : accepter une URL quelconque ; exposer la réponse
  DiddiPay brute ; inventer un champ obligatoire non publié par staging.
- Source : Agent, à valider
- Impact : checkout, DiddiPay, sécurité, frontend et OpenAPI.

### D-037 — Pagination et historique des commandes
- Date : 2026-11-26
- Phase / sous-lot : S23-B
- Décision : `GET /v1/orders` utilise `limit` (1–100, défaut 20) et un curseur
  opaque ; chaque commande expose `created_at`, `delivered_at` et un
  `status_history` horodaté.
- Pourquoi : éviter un contrat qui ne passe pas à l’échelle et permettre au
  frontend d’afficher l’heure de chaque étape sans reconstruire l’historique.
- Alternatives écartées : pagination par numéro de page ; timestamps calculés
  côté client ; exposer les événements internes complets.
- Source : Agent, à valider
- Impact : commandes, persistance payload, OpenAPI et frontend.

### D-038 — Réclamations et preuves V1
- Date : 2026-11-26
- Phase / sous-lot : S23-C
- Décision : ajouter la lecture par commande, calculer `claim_deadline` à
  `delivered_at + 72h`, utiliser des motifs contrôlés, accepter au maximum
  trois photos DiddiFiles et retourner un remboursement avec moyen et
  référence masquée, sans numéro de téléphone complet.
- Pourquoi : permettre le suivi du dossier dans l’application tout en
  limitant les données sensibles et les variations de motifs.
- Alternatives écartées : laisser le motif entièrement libre ; exposer le
  numéro de paiement complet ; stocker les preuves dans DiddiShop.
- Source : Agent, à valider
- Impact : claims, DiddiFiles, DiddiPay, support, OpenAPI et frontend.

### D-039 — Projection de suivi DiddiSend
- Date : 2026-11-26
- Phase / sous-lot : S23-D
- Décision : normaliser `courier` en `id/name/phone_masked/avatar_url/vehicle_type`
  et `position` en `latitude/longitude/updated_at`, tout en gardant DiddiSend
  comme source de vérité.
- Pourquoi : fournir un contrat stable pour la fiche coursier et la carte sans
  coupler le frontend aux variantes de payload du transporteur.
- Alternatives écartées : renvoyer le payload DiddiSend brut ; laisser le
  frontend gérer `lat/lng` et tous les alias ; dupliquer la vérité logistique.
- Source : Agent, à valider
- Impact : delivery, DiddiSend, commandes, OpenAPI et frontend.

### D-040 — Injection Portainer des paramètres d’exécution
- Date : 2026-11-26
- Phase / sous-lot : S24-A
- Décision : le Compose Portainer transmet explicitement les URLs des services,
  les clients S2S, les secrets de webhook, les paramètres de délais/finance et
  les marqueurs OTEL. Les valeurs sensibles restent injectées par Portainer
  ou le secret manager et ne sont jamais commitées.
- Pourquoi : une variable présente dans `portainer.env.example` mais non
  transmise au conteneur est silencieusement ignorée par l’application.
- Alternatives écartées : dépendre de variables implicites du shell ; mettre
  des secrets dans le dépôt ; réutiliser un seul credential S2S.
- Source : Utilisateur | Agent, à valider
- Impact : Portainer, Compose, DiddiFreeID, DiddiPay, DiddiSend,
  DiddiObserve et paramètres métier.

### D-041 — Compose canonique Portainer
- Date : 2026-11-26
- Phase / sous-lot : S24-B
- Décision : conserver `docker-compose.yml` comme fichier configuré par la
  stack Portainer existante, y déplacer le Compose staging complet, et créer
  `docker-compose.local.yml` pour le développement local.
- Pourquoi : la stack existante pointe déjà vers `docker-compose.yml` ; changer
  son nom de fichier aurait nécessité une reconfiguration de stack et pouvait
  laisser le déploiement sur l’ancien Compose sans toutes les variables.
- Alternatives écartées : modifier manuellement la stack Portainer ; conserver
  deux Compose staging concurrents ; laisser le fichier par défaut en mode
  développement.
- Source : Utilisateur | Agent, à valider
- Impact : Portainer, Docker Compose, documentation, déploiement staging et
  développement local.

### D-042 — Contrat réel du callback DiddiPay
- Date : 2026-11-26
- Phase / sous-lot : S24-C
- Décision : utiliser `DIDDI_SHOP_DIDDIPAY_WEBHOOK_SECRET` uniquement pour
  vérifier le HMAC-SHA256 entrant dans `X-DiddiPay-Signature`, sur le corps JSON
  exact envoyé par DiddiPay et sans timestamp. Adapter l’enveloppe DiddiPay
  `{id, type, occurred_at, data}` vers `ExternalEvent`, en résolvant le checkout
  depuis `data.checkout_id` ou `data.business_reference`.
- Pourquoi : `PAYMENT_CALLBACK_TARGETS` configure le secret côté DiddiPay et
  DiddiPay ne signe pas avec le credential S2S utilisé par DiddiShop pour ses
  appels sortants.
- Alternatives écartées : utiliser `X-Webhook-Signature`, signer un corps
  re-sérialisé côté Shop, ou réutiliser le secret client S2S.
- Source : Utilisateur | code DiddiPay cité par l’utilisateur | Agent
- Impact : webhook DiddiPay, configuration, checkout, commandes, inbox,
  sécurité, tests et documentation.

### D-043 — Scope exact des opérations DiddiSend
- Date : 2026-11-26
- Phase / sous-lot : S24-D
- Décision : demander `diddisend:deliveries:create` pour la création d’une
  livraison, avec `quote`, `read` et `cancel` pour les opérations associées.
  Ne plus demander `diddisend:deliveries:write`.
- Pourquoi : le code DiddiSend staging expose la permission de création sous
  `create`; `write` n’est pas le scope vérifié par sa politique de livraison.
- Alternatives écartées : conserver un scope générique `write` ; réutiliser le
  credential DiddiFood ; désactiver l’authentification staging.
- Source : code DiddiSend staging audité | Agent, à valider
- Impact : DiddiFreeID, DiddiShop, DiddiSend, configuration Portainer et
  recette E2E.

### D-044 — Identité S2S et callback DiddiSend
- Date : 2026-11-26
- Phase / sous-lot : S24-D
- Décision : utiliser le client explicite `diddishop-staging-diddisend` avec
  audience `diddisend`, origine `diddishop` et UUID technique dédié pour
  `X-User-ID` et `sender_user_id`. DiddiShop accepte les callbacks DiddiSend
  signés par `X-DiddiSend-Signature` au format `sha256=<digest>` et utilise un
  secret HMAC entrant distinct du secret client S2S.
- Pourquoi : le contrat DiddiSend transmis par l’équipe impose une identité
  par cible et sépare l’authentification sortante de la signature des
  événements entrants.
- Alternatives écartées : réutiliser `service_client_id` global ; envoyer
  l’UUID du vendeur comme sender technique ; réutiliser le secret DiddiPay ou
  le secret client pour les callbacks.
- Source : Utilisateur | Agent, à valider
- Impact : configuration, Compose, DiddiFreeID, DiddiSend, checkout,
  webhooks, tests et documentation.

### D-045 — Chargement compatible des clés JWT
- Date : 2026-11-27
- Phase / sous-lot : S24-E
- Décision : charger les clés JWKS avec `PyJWK.from_dict` et vérifier cette
  dépendance pendant la construction Docker.
- Pourquoi : l’image staging échouait sur `jwt.algorithms.RSAAlgorithm`, alors
  que PyJWT récent expose le chemin stable `PyJWK`.
- Alternatives écartées : désactiver la vérification JWT ; accepter un JWT
  sans signature ; modifier le contrat frontend ou DiddiSend.
- Source : incident staging | Agent, à valider
- Impact : authentification DiddiFreeID, image API, panier, checkout et tests.

### D-046 — Audience distincte pour JWT utilisateur et S2S
- Date : 2026-11-27
- Phase / sous-lot : S24-F
- Décision : ne pas exiger `aud` sur les JWT utilisateurs DiddiFreeID, car le
  contrat staging actuel fournit `iss=diddifree-id`, `sub` et `exp` sans claim
  `aud`. Exiger `aud=diddishop` sur les routes internes S2S. Rendre l’issuer
  `diddifree-id` obligatoire en staging.
- Pourquoi : la vérification frontend était incompatible avec les tokens
  réellement émis et le Compose remettait `diddishop` par défaut même quand
  l’audience était laissée vide.
- Alternatives écartées : ajouter artificiellement `X-Actor-ID`, désactiver
  toute validation d’issuer, ou modifier le token utilisateur sans contrat
  confirmé de DiddiFreeID.
- Source : incident staging et JWT observé par l’utilisateur | Agent
- Impact : authentification frontend, routes internes, Compose, configuration
  Portainer et tests.

### D-047 — Migrations avant démarrage de l’API staging
- Date : 2026-11-27
- Phase / sous-lot : S24-G
- Décision : le service API du Compose staging exécute `alembic upgrade head`
  puis démarre Uvicorn avec `exec`. Les migrations restent dans l’image et la
  base PostgreSQL conserve son volume persistant.
- Pourquoi : les migrations `0001` et `0002` existaient déjà, mais aucune
  commande ne les exécutait au démarrage ; la table `carts` manquait en staging.
  Ce modèle suit DiddiFood staging et le runner de démarrage des autres modules.
- Alternatives écartées : appliquer les migrations manuellement après chaque
  déploiement ; utiliser `Base.metadata.create_all()` ; modifier la base
  directement sans migration versionnée.
- Source : incident staging et comparaison DiddiFood/DiddiPay/DiddiSupport | Agent
- Impact : Dockerfile/Compose staging, démarrage API, PostgreSQL, runbook et tests.

### D-048 — Réhydrater les enums produit depuis PostgreSQL
- Date : 2026-11-27
- Phase / sous-lot : S24-H
- Décision : convertir `payload.status` en `ProductStatus` dans le repository
  SQL avant de reconstruire un `Product`.
- Pourquoi : la persistance JSON stocke correctement la valeur texte, mais les
  services panier et checkout utilisent ensuite l’API enum `.value`.
- Alternatives écartées : comparer partout des chaînes ; modifier le schéma
  SQL ; supprimer l’usage de l’enum du domaine.
- Source : erreur runtime staging `str has no attribute value` | Agent
- Impact : repository produit, panier, checkout et tests SQL.

### D-049 — Normaliser les réponses de devis DiddiSend
- Date : 2026-11-27
- Phase / sous-lot : S24-I
- Décision : accepter les montants numériques et les objets de devis contenant
  `amount_minor`, `quoted_price`, `delivery_fee`, `amount` ou `value`, puis
  retourner un montant entier XOF au domaine.
- Pourquoi : DiddiSend a renvoyé `quote` comme objet ; la conversion directe
  en entier provoquait HTTP 500. Les erreurs upstream de devis deviennent un
  502 métier explicite.
- Alternatives écartées : convertir aveuglément le dictionnaire en chaîne ;
  laisser l’exception Python remonter ; accepter silencieusement un montant nul.
- Source : traces Grafana/Portainer et contrat DiddiSend | Agent
- Impact : adaptateur DiddiSend, checkout, erreurs API et tests d’intégration.

### D-050 — Mapper le paiement Shop vers le contrat DiddiPay PaymentIntent
- Date : 2026-11-27
- Phase / sous-lot : S24-J
- Décision : envoyer `channel=mobile_money` et mapper `wave` vers `network=wave`,
  `mtn_momo` vers `network=mtn` et `orange_money` vers `network=orange`.
  Ne plus envoyer `payment_method` ni `return_url`.
- Pourquoi : le schéma staging DiddiPay expose `channel`/`network` et rejette
  les propriétés supplémentaires ; `return_url` n’est pas un champ accepté.
- Alternatives écartées : ajouter un support `cash` ; transmettre les champs
  Shop tels quels ; supprimer le moyen de paiement mobile money.
- Source : OpenAPI DiddiPay staging vérifiée le 2026-11-27 | Agent
- Impact : adaptateur DiddiPay, checkout, tests et documentation d’intégration.

### D-051 — Persister l’échec du PaymentIntent dans le checkout
- Date : 2026-11-27
- Phase / sous-lot : S24-K
- Décision : un résultat DiddiPay `status=failed` met immédiatement le checkout
  à `payment_failed` et persiste `payment_failure_code`,
  `payment_failure_message` et `payment_provider_status`. Le retry exige une
  nouvelle clé d’idempotence, sauvegarde d’abord `payment_pending`, puis
  conserve le résultat `payment_failed` ou `payment_succeeded`.
- Pourquoi : le checkout ne doit pas rester `payment_pending` après un échec
  terminal du PaymentIntent ; sinon la route retry refuse à tort la reprise.
- Alternatives écartées : déduire l’échec uniquement depuis un webhook futur ;
  autoriser le retry depuis `payment_pending` ; réutiliser la même clé.
- Source : incident staging et contrat DiddiPay | Utilisateur / Agent
- Impact : checkout application service, réponse API, persistance et retry.

### D-052 — Transmettre le téléphone client au PaymentIntent
- Date : 2026-11-27
- Phase / sous-lot : S24-L
- Décision : ajouter `customer_phone` au contrat interne PaymentIntent et le
  transmettre à DiddiPay dans le payload. Le checkout le conserve dans son
  résultat de paiement afin que les retries réutilisent le même téléphone.
- Pourquoi : PawaPay exige `customer_phone` pour un dépôt mobile money ; le
  checkout possédait déjà la valeur validée dans `recipient_phone`.
- Alternatives écartées : réutiliser `recipient_phone` comme nom externe ;
  demander au frontend de répéter le téléphone lors du retry ; modifier
  DiddiPay/PawaPay.
- Source : erreur staging `customer_phone is required by pawapay deposits` |
  Utilisateur / Agent
- Impact : contrat PaymentIntent, adaptateur DiddiPay, checkout et retries.

### D-053 — Réconcilier les checkouts historiques incohérents
- Date : 2026-11-27
- Phase / sous-lot : S24-M
- Décision : lors de la lecture d’un checkout, si son statut local est
  `payment_pending` mais que le paiement enregistré est `failed` ou
  `succeeded`, persister immédiatement le statut dérivé et les champs de
  diagnostic avant de retourner la réponse.
- Pourquoi : les checkouts créés avant S24-K peuvent rester bloqués en pending ;
  le correctif doit les rendre retryables sans migration destructive.
- Alternatives écartées : modifier directement la base ; autoriser le retry
  depuis pending ; supprimer les anciens checkouts.
- Source : logs staging du retry 409 et état persistant observé | Agent
- Impact : service checkout, GET checkout et route retry.

### D-054 — Récupérer le téléphone pour les retries historiques
- Date : 2026-11-27
- Phase / sous-lot : S24-L — correction post-vérification
- Décision : lors d’un retry, utiliser d’abord `payment.customer_phone`, puis
  récupérer `order.metadata.delivery_request.recipient_phone` pour les
  checkouts créés avant la propagation S24-L.
- Pourquoi : le retry staging réussissait techniquement mais PawaPay rejetait
  encore le dépôt avec `customer_phone is required` lorsque le paiement
  historique ne contenait pas ce champ.
- Alternatives écartées : demander au frontend de renvoyer le téléphone ;
  modifier directement les anciennes lignes en base ; redéployer sans test de
  régression.
- Source : résultat de retry fourni par l’utilisateur | Utilisateur / Agent
- Impact : checkout application service, retries historiques, contrat DiddiPay.

### D-055 — Interdire les paiements sans téléphone et identifier les rejeux
- Date : 2026-11-27
- Phase / sous-lot : S24-N
- Décision : complète D-052 et D-054. Le téléphone E.164 devient obligatoire
  dans la commande PaymentIntent et le JSON DiddiPay. Validation avant effets
  métier ; le retry recherche une valeur valide dans le paiement, puis les
  commandes historiques. Sans valeur valide : `422 PAYMENT_PHONE_REQUIRED`,
  sans appel, changement de clé ni incrément de tentative. L'entrée locale
  ne peut pas être effacée par une réponse fournisseur contenant `null`.
- Pourquoi : les tests routes + SQL + adaptateur réel reproduisent l'envoi
  sans téléphone et le maintien de valeurs invalides. Le simple mapping
  optionnel ne constituait pas une garantie.
- Alternatives écartées : modifier DiddiPay ; inventer un numéro ; demander
  systématiquement de recréer le checkout ; journaliser les téléphones.
- Source : Utilisateur (corriger dans DiddiShop uniquement) | Agent, à valider
- Impact : contrats, service checkout, adaptateur, tests et MkDocs ; aucun
  changement de schéma ou migration destructive.

### D-056 — Préserver l'idempotence et rendre son effet observable
- Date : 2026-11-27
- Phase / sous-lot : S24-N
- Décision : création/retry renvoient `Idempotency-Replayed: true|false`,
  décrit dans OpenAPI et exposé via CORS. Un rejeu conserve la réponse originale
  et ne réémet pas un paiement. Logs distincts pour rejeu et appel PaymentIntent,
  sans corps, téléphone, clé d'idempotence ni secret. Réhydrater CheckoutStatus
  après lecture SQL pour permettre GET et le rejeu avec les données persistées.
- Pourquoi : HTTP 200 et `payment_attempt=2` peuvent décrire une réponse
  mémorisée, pas une nouvelle tentative. Le test historique reproduit exactement
  ce comportement, sans conclure que c'est la cause certaine du dernier essai live.
- Alternatives écartées : vider les caches d'idempotence ; forcer un paiement
  avec une ancienne clé ; déduire la cause uniquement d'un statut HTTP.
- Source : Agent, à valider
- Impact : routes, observabilité, domaine checkout, documentation et tests.

### D-057 — Retour navigateur configurable, distinct du webhook
- Date : 2026-11-27
- Phase / sous-lot : S24-O
- Décision : complète D-050 et remplace la restriction URL de D-036 sur ce point.
  `return_url` Shop devient `callback_url` DiddiPay ; `return_target` est aussi
  supporté, jamais simultanément. Par défaut :
  `https://diddishop-backend.diddifree.com/payments/return`, page HTML publique
  neutre implémentée dans Shop. Pas de confirmation de paiement, redirection
  arbitraire, identifiant sensible ni état financier dans cette page.
- Pourquoi : choix délégué par l'utilisateur. DiddiSend et DiddiGo hébergent
  eux aussi un retour navigateur backend. Cela fournit une vraie route sur un
  domaine existant sans inventer un frontend ou un target DiddiPay provisionné.
- Alternatives écartées : utiliser le webhook comme returnUrl ; inventer un
  domaine d'app ; modifier DiddiPay/Portainer ; confirmer depuis `?status=paid`.
- Source : Utilisateur (« choisis selon les autres… on peut changer ») ; code
  DiddiSend `wallet/return_router.py`, settings et OpenAPI DiddiPay lus seulement.
- Impact : settings/Compose/templates, validation HTTPS DiddiFree (HTTP/local
  refusés), snapshots JSON paiement, reprise historique, MkDocs et tests.
  La cible Pay configurée prévaut sur l'URL par défaut. L'URL explicite du
  checkout prévaut sur les valeurs configurées. Aucune migration nécessaire.

### D-058 — Restituer l'action de paiement et les refus de retour explicites
- Date : 2026-11-27
- Phase / sous-lot : S24-O
- Décision : exposer `next_action` typée et mapper sa redirection vers
  `payment_url`. `requires_action` reste `payment_pending`. Conserver le
  retour indépendamment des réponses nullables. Retry avec corps facultatif
  pour corriger la destination et clé nouvelle ; une clé réutilisée avec un
  autre corps est refusée. Les quatre refus HTTP 422 de retour connus de Pay
  deviennent `payment_failed` avec leur code, sans prétendre qu'un intent existe.
- Pourquoi : sans URL Payment Page, le frontend ne peut pas poursuivre. Un
  refus explicite avant paiement doit être corrigeable, pas bloqué en pending.
- Alternatives écartées : déclarer tout 422/500/timeout comme échec certain ;
  exposer toute la réponse Pay ; contourner l'idempotence.
- Source : Agent, à valider ; OpenAPI et resolver DiddiPay vérifiés en lecture seule.
- Impact : adaptateur, application, contrat frontend, tests SQL/HTTP et docs.

### D-059 — Réhydrater les agrégats SQL et sauvegarder leur instance modifiée
- Date : 2026-11-27
- Phase / sous-lot : S24-P
- Décision : restaurer explicitement les enums Order (fulfillment/payment),
  Shop et DeliveryProjection à la construction, comme pour Checkout. Toute
  valeur inconnue reste rejetée, aucun statut par défaut inventé. La transition
  paiement sauvegarde la même instance que celle où paiement/Rewards ont été
  appliqués. La livraison réutilise l'instance retournée par sa transition et
  préserve les dates déjà enregistrées lors d'un rejeu.
- Pourquoi : cinq tests SQL/routes échouent avant correction. JSON transforme
  les enums en chaînes ; recharger un agrégat perd les changements non sauvés.
  Le défaut est masqué par les repositories mémoire retournant la même instance.
- Alternatives écartées : remplacer partout `.value` par `str` ; convertir en
  valeur par défaut ; forcer les états en staging ; demander un nouveau paiement.
- Source : rapport E2E du 27 novembre fourni par l'utilisateur ; tests locaux.
- Impact : domaine, services commandes/livraisons, tests SQL et recette. Aucun
  changement de schéma, de statut public ou activation de séquestration/release.

### D-060 — Restaurer les lectures autorisées et rejouer le callback original
- Date : 2026-11-27
- Phase / sous-lot : S24-P
- Décision : ajouter la lecture ShopService.get attendue par les contrôles
  d'accès ; maintenir get_public et les vérifications propriétaire. Ne plus
  transformer toute exception de lecture commande en faux 404, ni tout refus
  d'accès de transition en 409. Le webhook n'est acquitté dans l'inbox qu'après
  traitement réussi ; reprise via sa notification authentique, jamais un paiement
  supplémentaire ou un webhook de succès fabriqué en staging.
- Pourquoi : le rapport démontre l'appel à une méthode inexistante, et les tests
  reproduisent ces erreurs. Le paiement sandbox affiché ne suffit pas à déclarer
  la commande validée ; sa projection locale doit être persistée.
- Alternatives écartées : retirer les contrôles acheteur/vendeur ; utiliser
  X-Actor-ID en staging ; purger l'inbox ; muter manuellement les données.
- Source : Agent, à valider ; rapport E2E et tests de régression.
- Impact : boutiques, routes commandes, lectures livraison/claims existantes,
  documentation de reprise ; aucune mutation Portainer.

### D-061 — Rendre explicites les coordonnées du sender DiddiSend
- Date : 2026-11-27
- Phase / sous-lot : S24-Q
- Décision : transmettre `sender_phone` et `sender_email` depuis deux variables
  dédiées (`DIDDISEND_SENDER_PHONE` et `DIDDISEND_SENDER_EMAIL`) dans chaque
  création DiddiSend. Refuser une configuration staging incomplète au démarrage.
- Pourquoi : DiddiSend retourne HTTP 422 sans ces champs ; le vendeur pouvait
  déjà passer la commande à `READY_FOR_PICKUP`, laissant `delivery_id` vide.
  Les coordonnées ne sont pas disponibles dans l’entité Shop et ne doivent pas
  être inventées ni prises depuis l’acheteur.
- Alternatives écartées : utiliser le téléphone/email acheteur, envoyer des
  valeurs fictives, modifier DiddiSend ou persister manuellement une livraison.
- Source : rapport staging fourni par l’utilisateur ; contrat DiddiFood audité.
- Impact : settings, Compose, checkout, adaptateur DiddiSend, configuration
  Portainer hors dépôt, tests et documentation.

### D-062 — Générer l’email technique sender quand il est absent
- Date : 2026-11-27
- Phase / sous-lot : S24-Q
- Décision : rendre `DIDDISEND_SENDER_EMAIL` facultatif. Si aucune adresse n’est
  fournie, générer `digits(phone)@diddifree.com` pour le payload DiddiSend.
- Pourquoi : le sender possède un téléphone autorisé mais peut ne pas avoir de
  boîte email. L’adresse technique est stable, non personnelle et respecte le
  contrat de champ email sans inventer l’adresse d’un utilisateur.
- Alternatives écartées : utiliser l’email de l’acheteur, envoyer `null`,
  bloquer toute livraison sans boîte mail.
- Source : Utilisateur ; contrat DiddiSend.
- Impact : checkout, configuration, contrat DiddiSend et tests.

### D-063 — Contrat stock en 422 dédié
- Date : 2026-11-27
- Phase / sous-lot : S24-R
- Décision : répondre HTTP `422` avec `INSUFFICIENT_STOCK` et les quantités
  demandée/disponible pour l’ajout et la modification d’une ligne panier.
- Pourquoi : le frontend doit afficher une erreur métier stable, et la demande
  est syntaxiquement valide mais impossible dans l’état courant du stock.
- Alternatives écartées : `409 CONFLICT` générique et analyse du message texte.
- Source : Utilisateur.
- Impact : panier, handler d’erreurs, contrat frontend et tests.

### D-064 — Normaliser l’expiration sans inventer un état financier
- Date : 2026-11-27
- Phase / sous-lot : S24-R
- Décision : convertir `expires_at` fourni par DiddiPay en ISO 8601 UTC avec
  suffixe `Z` dans la réponse Shop. DiddiPay reste source de vérité ; sans
  webhook final, le checkout reste `payment_pending` et aucun état local
  `payment_expired` n’est créé.
- Pourquoi : DiddiPay expose `expires_at` dans `next_action` mais pas d’état
  `expired` dans son contrat PaymentIntent ; une expiration locale pourrait
  contredire un succès tardif confirmé par webhook.
- Alternatives écartées : timer local Shop, changement automatique en
  `payment_failed`, état public non supporté par DiddiPay.
- Source : contrat DiddiPay audité et utilisateur.
- Impact : contrat checkout, adaptateur Pay, réponse frontend et retry.

### D-065 — Exposer le payeur et changer le moyen au retry
- Date : 2026-11-27
- Phase / sous-lot : S24-R
- Décision : exposer `payment.customer_phone` complet et
  `payment.payment_method`. Autoriser `payment_method` dans le corps du retry,
  avec une clé d’idempotence nouvelle.
- Pourquoi : le produit exige l’affichage du numéro et permet de reprendre un
  échec avec Wave, MTN MoMo ou Orange Money.
- Alternatives écartées : numéro masqué et conservation obligatoire du moyen
  précédent.
- Source : Utilisateur.
- Impact : checkout, schéma frontend, adaptateur DiddiPay et tests.

### D-066 — Fermer les contrats de remboursement et de preuves photo
- Date : 2026-11-27
- Phase / sous-lot : S24-S
- Décision : exposer les états de remboursement en minuscules avec l’ensemble
  `not_requested|pending|processing|succeeded|failed`, normaliser le moyen vers
  `wave|mtn_momo|orange_money`, et exiger la reprise exacte des headers de la
  session DiddiFiles avant confirmation/attachement.
- Pourquoi : ces valeurs correspondent au contrat DiddiPay vérifié. DiddiFiles
  ne fournit actuellement qu’une durée de signature d’upload, pas une règle
  démontrée de purge des fichiers pending non joints.
- Alternatives écartées : chaîne libre côté OpenAPI, conversion en majuscules,
  expiration locale inventée et modification des headers signés.
- Source : code DiddiPay/DiddiFiles audité en lecture seule ; contrat produit.
- Impact : claims, finance, réponses frontend et documentation d’intégration.

### D-067 — Normaliser les erreurs claims et le suivi coursier
- Date : 2026-11-27
- Phase / sous-lot : S24-T
- Décision : conserver HTTP `409` pour `CLAIM_WINDOW_EXPIRED` et
  `CLAIM_ALREADY_OPEN`; normaliser `vehicle_type` vers le catalogue DiddiSend
  (`motorbike`, `cargo_bike`, `tricycle`, `car`, `van`, `truck`) et conserver
  `position.updated_at` nullable si la source ne l’envoie pas.
- Pourquoi : les erreurs représentent un conflit d’état, le catalogue est
  défini par DiddiSend, et Shop ne doit pas fabriquer l’heure d’une position.
- Alternatives écartées : HTTP 422 pour les claims, chaîne libre frontend,
  timestamp local de réception.
- Source : code DiddiSend audité en lecture seule ; utilisateur ; contrat Shop.
- Impact : claims, projection delivery, OpenAPI et frontend.

### D-068 — Exposer la destination et ne pas fabriquer une ETA
- Date : 2026-11-27
- Phase / sous-lot : S24-U
- Décision : exposer les coordonnées de destination déjà capturées dans la
  commande via `dropoff_latitude`/`dropoff_longitude`, et exposer une
  `eta_minutes` nullable uniquement quand DiddiSend la fournit réellement.
- Pourquoi : les coordonnées existent déjà dans le contrat de checkout et
  partent vers DiddiSend ; en revanche le détail DiddiSend ne garantit pas une
  ETA live stable. Une estimation locale serait trompeuse.
- Alternatives écartées : recalculer l’ETA côté Shop depuis le devis, inventer
  un timestamp d’arrivée, ou modifier DiddiSend depuis ce dépôt.
- Source : contrat DiddiSend audité en lecture seule ; Agent, décision
  prudente et réversible.
- Impact : réponses commande/livraison, projection delivery, documentation et
  frontend.

### D-069 — Réhydrater les coordonnées sender au rejeu
- Date : 2026-11-27
- Phase / sous-lot : S24-V
- Décision : injecter les coordonnées sender configurées dans le payload juste
  avant chaque création DiddiSend si elles manquent du snapshot historique.
- Pourquoi : un déploiement ne réécrit pas les anciennes commandes ; attendre
  une nouvelle commande laisserait les commandes déjà payées définitivement
  bloquées à `READY_FOR_PICKUP`.
- Alternatives écartées : migration destructive des snapshots, modification
  de DiddiSend, ou demander au vendeur de recréer la commande.
- Source : diagnostic staging en lecture seule et utilisateur ; Agent,
  correction réversible à valider après rejeu staging.
- Impact : service delivery, intégration DiddiSend, anciennes commandes et
  recette staging.

### D-070 — Réutiliser la référence PaymentIntent pour DiddiSend
- Date : 2026-11-27
- Phase / sous-lot : S24-W
- Décision : transmettre `order.metadata.payment_intent_id` comme
  `origin_payment_reference` pour toute livraison `prepaid_by_origin=true`.
- Pourquoi : DiddiSend doit vérifier le PaymentIntent DiddiPay déjà confirmé ;
  il ne doit pas créer ni initier un second paiement. La lecture au moment de
  `/ready` couvre les commandes historiques.
- Alternatives écartées : créer un nouveau paiement, réutiliser l’idempotency
  key comme référence financière, ou désactiver la vérification DiddiSend.
- Source : contrat et code DiddiSend audités en lecture seule ; rapport E2E
  staging ; Agent, décision à valider au rejeu.
- Impact : delivery, checkout/order metadata, DiddiSend et recette paiement.

### D-071 — Ne pas masquer un échec de création DiddiSend en HTTP 500
- Date : 2026-11-27
- Phase / sous-lot : S24-X
- Décision : mapper les réponses HTTP non réussies de `POST /v1/deliveries`
  vers `502 DELIVERY_CREATION_UNAVAILABLE`, en conservant la commande
  `READY_FOR_PICKUP` et la clé d’idempotence de création.
- Pourquoi : DiddiSend peut refuser la création après validation du trajet et
  du tarif ; un 500 Shop opaque empêche le diagnostic et donne l’impression
  qu’une nouvelle commande ou un nouveau paiement est nécessaire.
- Alternatives écartées : créer un second PaymentIntent, désactiver la
  vérification prépayée, ou modifier DiddiSend/DiddiPay depuis ce dépôt.
- Source : recette staging du 27 novembre 2026 ; code DiddiPay/DiddiSend audité
  en lecture seule ; Agent, décision prudente à valider en rejeu.
- Impact : adaptateur DiddiSend, API `/ready`, observabilité et runbook.

### D-072 — Visibilité inter-client du PaymentIntent à traiter hors DiddiShop
- Date : 2026-11-27
- Phase / sous-lot : S24-X
- Décision : conserver le PaymentIntent sous le client DiddiShop et demander
  un contrat DiddiPay/DiddiSend de lecture inter-service autorisée. DiddiShop
  ne réutilise pas le credential DiddiSend pour créer le paiement et ne
  transmet pas de secret ou de client propriétaire dans le payload livraison.
- Pourquoi : DiddiPay retourne 404 lorsque le `client_id` du lecteur diffère
  de celui qui possède l’intention ; changer seulement le payload Shop ne
  peut pas résoudre cette règle d’autorisation.
- Alternatives écartées : partager un client S2S entre services, désactiver la
  vérification du paiement, ou considérer le 404 comme preuve d’un paiement
  absent.
- Source : code DiddiPay/DiddiSend audité en lecture seule et trace E2E ; Agent,
  à valider par les équipes Pay/Send.
- Impact : contrat DiddiPay, vérification DiddiSend, recette E2E ; aucun
  déploiement Portainer.

### D-073 — Aligner la référence de livraison sur le PaymentIntent
- Date : 2026-11-28
- Phase / sous-lot : S24-Y
- Décision : envoyer à DiddiSend `order_reference` égal à la
  `business_reference` du PaymentIntent (`diddishop:checkout:{checkout_id}`),
  sans modifier `quoted_price`, qui reste le montant de livraison en XOF.
- Pourquoi : la vérification DiddiPay exige une référence strictement égale ;
  l’ancien alias `shop-order:{order_id}` provoquait le prochain rejet après
  correction du mode `coverage`.
- Alternatives écartées : envoyer le total du paiement comme prix de livraison,
  créer un second PaymentIntent ou désactiver la vérification de référence.
- Source : contrat Pay/Send transmis le 2026-11-28 ; code Shop audité ; Agent,
  décision à valider en staging.
- Impact : checkout, livraison, callbacks DiddiSend et recette E2E.

### D-074 — Compatibilité du contexte DiddiSupport
- Date : 2026-11-28
- Phase / sous-lot : S24-Z
- Décision : exposer l’alias `/internal/v1/support/order/{order_id}/context`
  et normaliser les réponses vers l’enveloppe `diddi.context.v1`.
- Pourquoi : le client DiddiSupport utilise le singulier et attend le protocole
  standard ; l’alias évite une rupture pendant la migration.
- Alternatives écartées : modifier uniquement DiddiSupport, supprimer la route
  plurielle, ou conserver l’enveloppe historique non versionnée.
- Source : rapport d’intégration DiddiSupport du 2026-11-28 ; Agent, à valider
  par le rejeu staging.
- Impact : route Support, OpenAPI, documentation et test de liaison.

### D-075 — Politique d'arrondi monétaire XOF
- Date : 2026-11-28
- Phase / sous-lot : S25-A
- Décision : arrondir vers le haut tout montant dû, prix, frais, paiement,
  remboursement, remise, récompense, devis ou payout ; arrondir vers le bas
  tout solde disponible. Utiliser `Decimal`, sans migration de base.
- Pourquoi : garantir des montants XOF entiers et éviter qu'un solde rendu
  disponible dépasse le solde réellement détenu.
- Alternatives écartées : Python `round()` bancaire, conversion float, arrondi
  vers le bas des créances, ou modification destructive des données existantes.
- Source : Utilisateur ; contrat XOF DiddiShop.
- Impact : contrats API, catalogue, checkout, finance, webhooks et adaptateurs
  DiddiPay/DiddiSend/DiddiRewards ; contrat externe à appliquer dans leurs
  dépôts respectifs.

### D-076 — Modification des informations d’une boutique
- Date : 2026-11-30
- Phase / sous-lot : S25-B
- Décision : ajouter `PATCH /v1/shops/{shop_id}` pour le propriétaire, avec
  mise à jour partielle du nom, de l’adresse de retrait et des coordonnées.
- Pourquoi : le vendeur doit pouvoir corriger ses informations sans recréer la
  boutique ni modifier son identifiant ou son statut.
- Alternatives écartées : recréation de boutique, route publique ou modification
  du statut dans cette même route.
- Source : Utilisateur.
- Impact : module Shops, OpenAPI, frontend vendeur et documentation.

### D-080 — Erreurs amont normalisées et X-Request-ID sur toute réponse (ticket coord 244)
- Date : 2026-12-03
- Phase / sous-lot : ticket 244
- Décision : un handler global convertit `httpx.HTTPStatusError` en JSON
  (404 et 409 amont conservés, autres erreurs en 502 `UPSTREAM_ERROR`, sans
  corps amont). Le middleware de corrélation répond lui-même aux erreurs
  inattendues en JSON 500 `INTERNAL_ERROR` avec `X-Request-ID`.
- Pourquoi : un 4xx de DiddiFiles ou DiddiSend devenait un 500 texte sans
  identifiant de requête (règle d'architecture 8).
- Alternatives écartées : try/except dans chaque adaptateur ; propager le 4xx
  amont tel quel au client.
- Source : Agent (à valider) ; ticket 244.
- Impact : `main.py`, `core/middleware.py`, tous les adaptateurs HTTP.

### D-078 — Jetons opérateur et service sur les routes admin (ticket coord 246)
- Date : 2026-12-03
- Phase / sous-lot : ticket 246
- Décision : le claim unique `role` (admin, backoffice, support, service) est
  lu comme la liste `roles`. Un jeton qui porte un `aud` doit nommer DiddiShop
  (`jwt_audience`, défaut `diddishop`) ; un jeton sans `aud` reste accepté
  sans audience. La signature est toujours vérifiée en premier.
- Pourquoi : les jetons DiddiFreeID des opérateurs et des services n'étaient
  pas reconnus (403 / 401), donc personne ne pouvait décider une réclamation.
- Alternatives écartées : désactiver la vérification d'audience pour tous les
  jetons ; accepter n'importe quel `aud`.
- Source : Agent (à valider) ; zone critique approuvée par l'utilisateur.
- Impact : `core/auth_deps.py`, routes admin, claims, livraison, commandes.

### D-077 — Code de livraison et livraisons sans coursier (ticket coord 247)
- Date : 2026-12-03
- Phase / sous-lot : ticket 247
- Décision : stocker `pins.delivery_pin` de la réponse de création DiddiSend
  comme `dropoff_code` (conservé par les événements suivants), le montrer à
  l'acheteur et aux opérateurs seulement, et traiter `delivery.cancelled` et
  `delivery.no_courier_found` en annulant la commande, rendant le stock et
  demandant le remboursement, sans rappeler l'annulation DiddiSend.
- Pourquoi : sans PIN aucune commande ne peut atteindre DELIVERED ; sans cette
  gestion une commande payée restait bloquée en READY_FOR_PICKUP.
- Alternatives écartées : régénérer le PIN à la demande ; afficher le code au
  vendeur ; laisser l'opérateur annuler à la main.
- Source : Agent (à valider) ; ticket 247.
- Impact : delivery, finance, webhooks, contrat DiddiSend. Le PIN de retrait
  (`pickup_pin`) n'est pas conservé : à traiter si DiddiSend l'exige.

### D-081 — Une photo doit venir d'une upload-session du même produit (ticket coord 249)
- Date : 2026-12-03
- Phase / sous-lot : ticket 249
- Décision : DiddiShop mémorise sur le produit les `file_id` émis par ses
  upload-sessions (`pending_photo_file_ids`, 16 au plus) et n'attache une photo
  que si son `file_id` y figure. Refus : 409 CONFLICT.
- Pourquoi : DiddiFiles ne connaît que l'identité technique de DiddiShop et ne
  renvoie ni propriétaire ni métadonnées ; un vendeur pouvait attacher le
  fichier d'un autre.
- Alternatives écartées : demander à DiddiFiles le `product_id` (non exposé) ;
  table dédiée avec migration (inutile, le produit est stocké en JSON).
- Source : Agent (à valider) ; ticket 249.
- Impact : catalogue. Un fichier téléversé avant ce correctif et pas encore
  attaché doit être renvoyé via une nouvelle upload-session.

### D-082 — Écarts de contrat mineurs alignés (ticket coord 250)
- Date : 2026-12-03
- Phase / sous-lot : ticket 250
- Décision : refus de propriété boutique/produit en 403 FORBIDDEN ; produit
  inconnu ou ligne de panier absente en 404 ; un produit `draft` n'est lisible
  que par son propriétaire et les opérateurs (404 sinon) ; listes catalogue
  paginées (`limit` 1 à 100 défaut 100, `cursor`, `next_cursor`) ; annulation
  d'une commande déjà annulée documentée comme idempotente (200).
- Pourquoi : le contrat annonce ces statuts ; les brouillons fuyaient sans jeton.
- Alternatives écartées : défaut `limit=50` (casserait les écrans qui lisent tout
  d'un coup) ; 409 pour l'annulation répétée.
- Source : Agent (à valider) ; ticket 250.
- Impact : catalogue, panier, boutiques, frontend (refus 403 et pagination).
  Non traité : point 5 (staging en retard, déploiement) et point 6
  (`recipient_phone` = téléphone payeur PawaPay, décision produit).

### D-084 — Fin des remboursements par relecture de DiddiPay (ticket coord 253)
- Date : 2026-12-03
- Phase / sous-lot : ticket 253
- Décision : lire le statut de la réponse de remboursement ; sinon une boucle de fond
  (60 s, `REFUND_RECONCILIATION_INTERVAL_SECONDS`, 0 = off) relit `refunded_amount` de
  l'intent DiddiPay et règle la commande (REFUNDED ou PARTIALLY_REFUNDED) et la
  réclamation liée. Un remboursement jamais demandé est redemandé (même clé).
- Pourquoi : DiddiPay n'envoie pas `payment.refunded` aux modules ; Shop l'attendait.
- Alternatives écartées : attendre le callback (ticket 278 envoyé, non bloquant) ;
  mise à jour à la lecture d'une commande (GET qui écrit, dépend de DiddiPay).
- Source : Agent (à valider) ; ticket 253.
- Impact : finance, orders (liste par statut de paiement), adaptateur DiddiPay, lifespan.
  Premier travail de fond lancé par l'API : à surveiller au déploiement.

### D-079 — Échec de paiement : stock rendu, retry refusé sur commande annulée (ticket coord 245)
- Date : 2026-12-03
- Phase / sous-lot : ticket 245
- Décision : sur `payment.failed`, le stock des commandes annulées est rendu
  (clé idempotente par commande et produit). `POST /v1/checkouts/{id}/retry`
  répond 409 si une commande du checkout est `CANCELLED`.
- Pourquoi : le stock restait bloqué, et un retry ouvrait un paiement sur une
  commande annulée (un paiement réussi aurait bloqué l'argent).
- Alternatives écartées : ressusciter la commande (CANCELLED est terminal, le
  stock peut manquer, la réservation Rewards est déjà libérée).
- Source : Agent (à valider) ; ticket 245. Réversible.
- Impact : checkout, commandes, stock. Les anciens checkouts dont la commande
  est restée `PAYMENT_PENDING` gardent le retry.

### D-085 — Expiration des commandes non payées et paiement tardif (travail de fond B)
- Date : 2026-12-03
- Phase / sous-lot : travail de fond manquant, lot B
- Décision : traiter `payment.cancelled` comme `payment.failed` ; une boucle (60 s) annule
  l'intent DiddiPay puis les commandes `PAYMENT_PENDING` de plus de 30 min
  (`UNPAID_ORDER_EXPIRY_MINUTES`) ; un `payment.succeeded` sur commande annulée passe à
  `REFUND_PENDING` (remboursé par la boucle du ticket 253) et ne la rouvre pas.
- Pourquoi : le stock restait réservé pour toujours, `payment.cancelled` était ignoré, et DiddiPay
  peut rouvrir un paiement annulé s'il aboutit tard (ticket DiddiPay 226).
- Alternatives écartées : annuler localement sans demander à DiddiPay (risque de paiement
  tardif sur commande annulée) ; rouvrir la commande annulée ; délai codé en dur.
- Source : Agent (à valider) ; délai de 30 min proposé, non confirmé.
- Impact : orders, checkout (service d'expiration), adaptateur DiddiPay, lifespan, workers.

### D-086 — Expiration de la confirmation vendeur (travail de fond A)
- Date : 2026-12-03
- Phase / sous-lot : travail de fond manquant, lot A (plan P5 : « expiration confirmation vendeur à 24 h »)
- Décision : la boucle d'expiration (60 s) appelle `expire_overdue_seller_confirmations` : toute
  commande `TO_CONFIRM` dont `seller_confirmation_deadline` est passée est annulée
  (`seller_unresponsive`, acteur `system`), stock rendu, remboursement demandé.
- Pourquoi : `expire_seller_confirmation` existait mais personne ne l'appelait : l'argent de
  l'acheteur et le stock restaient bloqués.
- Alternatives écartées : délai décompté depuis le paiement (le champ existant part de la
  création, au plus 30 min d'écart avec l'expiration des impayés) ; laisser le support annuler.
- Source : Plan (24 h) ; Agent (à valider) pour le mécanisme.
- Impact : finance, lifespan. Pas de nouveau réglage : `EXPIRY_SWEEP_INTERVAL_SECONDS` (0 coupe).

### D-087 — Faits envoyés à DiddiRewards (outbox + worker)
- Date : 2026-12-08
- Phase / sous-lot : travail de fond, point C (outbox) lié au protocole des faits (coord, 2026-11-25, ticket 068)
- Décision : Shop signale à DiddiRewards `order.paid`, `order.refunded` et `order.cancelled`
  (`POST /internal/v1/rewards/integrations/diddishop/facts`, scope `diddirewards:facts:report`,
  `Idempotency-Key` = `fact_id` = `diddishop:<type>:<order_id>`). Les faits attendent dans une
  table dédiée `rewards_fact_outbox` ; une boucle (5 s) les envoie. Rewards en panne, lent ou
  scope manquant (5xx, timeout, 401/403/408/425/429) : réessai avec délai croissant (5 s à 5 min),
  jamais abandonné. Refus 400/404/409/422 : marqué `failed`, jamais renvoyé, log d'erreur.
  Les faits livrés sont purgés après 14 jours (`DIDDI_SHOP_REWARDS_FACTS_RETENTION_DAYS`).
  Les `actions` de la réponse ne sont pas confirmées : Shop n'a pas encore de portefeuille vendeur ;
  Rewards les renvoie tant qu'elles ne sont pas confirmées (log `rewards.action.not_handled`).
- Moments : `order.paid` à la livraison confirmée (commande finie et argent reçu en ligne, pas
  au paiement : le vendeur peut encore refuser ou laisser expirer) ; `order.refunded` seulement
  pour une commande déjà signalée payée (`full` faux pour un remboursement partiel, fact_id suffixé) ;
  `order.cancelled` seulement pour une commande annulée avant paiement. Le montant est le total
  avant remise (`total_minor` + remise) ; `professional_id` = propriétaire de la boutique ;
  `customer_id` = `delivery_request.customer_user_id`, jamais inventé (fait ignoré s'il manque).
- Pourquoi : la décision de coord demande à chaque service de signaler les faits, Rewards décide ;
  rien n'était envoyé, donc ni parrainage ni bonus professionnel pour Shop.
- Limite connue : l'écriture du fait n'est pas dans la transaction de la commande (le store ouvre sa
  propre session, comme l'outbox d'événements). Le fait est idempotent : un rejeu du webhook de
  livraison l'écrit une fois. Un arrêt exact entre la sauvegarde et l'écriture n'est rattrapé
  que par ce rejeu.
- Alternatives écartées : flux Redis (le protocole de coord retire Redis pour Rewards) ; réutiliser
  la table `outbox_events` (mélange événements de domaine et faits, pas de statut `failed`) ;
  `order.paid` au paiement (signalerait des commandes ensuite remboursées).
- Source : Utilisateur (outbox + worker vers Rewards, 2026-12-08) ; Agent (à valider) pour les moments.
- Impact : orders (hooks de transition), rewards (facts, store SQL), adaptateur Rewards, lifespan,
  settings, migration 0003. Qualification d'un parrainage par un achat Shop : règle de campagne
  côté Rewards (`referral_qualifying_services`), aucun changement Shop.

### D-088 — Snapshot financier figé à la création de la commande (portefeuille vendeur, lot W1)
- Date : 2026-12-08
- Phase / sous-lot : portefeuille vendeur W1 (cadrage : `docs/architecture/SELLER_WALLET_DESIGN.md`)
- Décision : chaque commande reçoit à sa création `metadata["financial"]` : articles, livraison,
  remise Rewards, `commission_bps` du réglage `DIDDI_SHOP_SELLER_COMMISSION_BPS` (0 à 10000, défaut
  1000), commission, part vendeur (`seller_net_minor`) et empreinte SHA-256. Jamais recalculé.
  La commission porte sur les articles seuls (la livraison revient à DiddiSend), la remise Rewards
  n'est pas déduite du vendeur (financée par Diddi), la commission est arrondie au franc supérieur
  (la part vendeur au franc inférieur). `seller_net_minor` est envoyé à Rewards comme
  `professional_payout_minor` (il valait 0 : aucune part vendeur n'existait) et sert à la release V2.
  Les commandes sans snapshot gardent l'ancien comportement.
- Pourquoi : sans part vendeur figée, ni le portefeuille, ni la confirmation Rewards, ni la release
  ne savent ce que le vendeur gagne ; un changement de commission ne doit pas toucher les commandes
  existantes.
- Alternatives écartées : commission recalculée à la livraison ; commission sur le total livraison
  comprise ; déduire la remise Rewards de la part vendeur ; arrondi à l'entier le plus proche.
- Source : Utilisateur (articles seuls, remise non déduite, commission variable, arrondi validé le
  2026-12-08 : commission vers le haut, part vendeur vers le bas).
- Impact : orders (domaine `financial.py`), checkout, finance (release), settings, lifespan.

### D-089 — Portefeuille vendeur : registre et crédit à la livraison (lot W2)
- Date : 2026-12-08
- Phase / sous-lot : portefeuille vendeur W2 (cadrage : `docs/architecture/SELLER_WALLET_DESIGN.md`)
- Décision : un portefeuille par boutique (`seller_wallets`) et un registre de lignes jamais
  modifiées (`seller_wallet_entries`, clé d'idempotence unique) ; les soldes `pending / available /
  reserved` sont modifiés avec la ligne dans UNE transaction (verrou de ligne, création du
  portefeuille au premier crédit). `available` peut être négatif, `pending` et `reserved` jamais.
  À la livraison (`delivery.delivered`), la part vendeur du snapshot est créditée une fois
  (`diddishop:order:{id}:seller-earning:v1`) : en `available` si `DIDDI_SHOP_SELLER_FUNDS_HOLD_HOURS`
  vaut 0 (V1), en `pending` sinon. Jamais de crédit au paiement. Une commande sans snapshot n'est pas
  créditée (log `wallet.credit_skipped_no_snapshot`) : le rattrapage W7 s'en charge.
  Lecture : `GET /v1/seller/shops/{shop_id}/wallet` et `.../wallet/entries` (propriétaire seulement).
- Pourquoi : Shop ne savait pas ce qu'il doit à un vendeur ; l'écriture atomique évite qu'un solde et
  son registre divergent, et la clé unique rend un webhook rejoué sans effet.
- Alternatives écartées : solde recalculé à la lecture (lent, pas de verrou pour les retraits) ;
  un portefeuille par propriétaire (écarté par l'utilisateur) ; crédit au paiement.
- Source : Utilisateur (cadrage validé) ; Agent (à valider) pour le détail technique.
- Impact : module `wallet`, delivery (appel après la livraison), lifespan, migration `0003_seller_wallet`
  (en conflit de numéro avec la migration des faits Rewards : au merge, l'une devient 0004).
- Vérifié : tests unitaires (SQLite) et, sur PostgreSQL 16 jetable (Docker), 30 crédits concurrents sur
  10 clés = 10 lignes, montée puis descente de la migration.

### D-090 — Portefeuille vendeur : un remboursement reprend la part du vendeur, solde négatif autorisé (lot W3)
- Date : 2026-12-08
- Phase / sous-lot : portefeuille vendeur W3
- Décision : quand une réclamation est décidée en faveur de l'acheteur (`BUYER` ou `PARTIAL`), Shop
  écrit une ligne `order_reversed` : part vendeur × remboursé / total de la commande, arrondie vers le
  haut, jamais plus que ce que la commande a rapporté (tous remboursements confondus). La ligne est écrite
  à la demande de remboursement, pas à son règlement : le vendeur ne peut pas retirer ce qui est déjà
  dû. L'argent encore retenu (`pending`) pour la commande est repris d'abord, le reste sur `available`,
  qui peut passer sous zéro (dette). Une commande jamais créditée ne donne aucune ligne. Idempotent par
  opération de remboursement. Les remboursements avant livraison (annulation, expiration, échec de
  livraison) ne touchent pas le portefeuille : rien n'avait été crédité.
  Lecture : `debt_minor` dans le portefeuille vendeur ; `GET /v1/admin/shop/seller-wallets?negative=true`
  (admin, support ou service) liste les boutiques en dette, la plus endettée d'abord, avec la dette totale.
- Pourquoi : sans reprise, un acheteur remboursé laisserait le vendeur avec l'argent ; le solde négatif
  (décision de l'utilisateur) évite de bloquer ou de perdre un remboursement quand le vendeur a déjà retiré.
- Alternatives écartées : reprise au règlement du remboursement (fenêtre de retrait) ; refuser le
  remboursement si le solde est insuffisant ; reprise sur la commission seule.
- Source : Utilisateur (prorata, solde négatif, liste admin) ; Agent (à valider) pour le moment de la reprise.
- Impact : module `wallet`, finance (`decide`), router admin, lifespan.
- Vérifié : tests unitaires et requêtes de dette sur PostgreSQL 16 jetable (Docker).

### D-091 — Retraits vendeur via DiddiPay (portefeuille vendeur, lot W4)
- Date : 2026-12-08
- Phase / sous-lot : portefeuille vendeur W4
- Décision : le vendeur configure un bénéficiaire par boutique (réseau `orange|wave|mtn|moov` et numéro
  international), demande un devis (frais et minimum propres à Shop : `DIDDI_SHOP_SELLER_MIN_WITHDRAWAL_XOF`
  5000, `DIDDI_SHOP_SELLER_WITHDRAWAL_FEE_XOF` 0, validité 900 s), puis confirme avec une `Idempotency-Key`.
  Shop RÉSERVE l'argent (available vers reserved, une transaction, refus si `available` insuffisant, donc
  si négatif) AVANT d'appeler DiddiPay `POST /payouts` (`beneficiary_destination` mobile money, montant
  net des frais, `business_reference` `diddishop:shop:{shop}:withdrawal:{id}`, clé = clé de la demande).
  Un refus 4xx définitif (hors 401/403/408/425/429) rend la réserve tout de suite ; un résultat inconnu
  (5xx, délai, 401/403) laisse la réserve et passe en `processing` : une boucle (60 s) relit le payout
  par `business_reference` et, s'il n'existe pas (404), le recrée avec la MÊME clé. Le callback
  `payout.<statut>` (même route signée que les paiements) solde ou rend la réserve, une seule fois ;
  un statut final contradictoire est refusé ; `disputed` garde l'argent réservé pour un humain. Retrait
  bloqué (409 `WITHDRAWAL_BLOCKED_BY_CLAIM`) tant qu'une réclamation est ouverte sur une commande déjà
  créditée à la boutique (V1, décision de l'utilisateur).
- Différences avec DiddiFood : Shop envoie `beneficiary_destination` (DiddiPay l'exige hors local/test,
  Food ne l'envoie pas) ; un 404 à la relecture recrée le payout au lieu de réessayer sans fin ; un refus
  définitif rend la réserve sans attendre.
- Pourquoi : un retrait lent, perdu ou refusé ne doit jamais laisser le vendeur dépenser deux fois, ni
  bloquer son argent pour toujours.
- Alternatives écartées : appeler DiddiPay avant de réserver ; frais repris de DiddiPay (il n'en a pas) ;
  laisser tout échec en `processing` (argent bloqué).
- Source : Utilisateur (frais et minimum propres à Shop, blocage par réclamation dès la V1) ; Agent (à valider)
  pour la relecture avec recréation et le refus définitif immédiat.
- Impact : module `wallet` (domaine, infra SQL et mémoire, `withdrawals.py`, routes), adaptateur DiddiPay,
  webhook DiddiPay, réclamations (`list_open_order_ids`), lifespan (boucle, `workers/periodic.py` identique
  à celui du lot B), migration `0004_seller_withdrawals`, scopes `diddipay:payouts:read|write`.
- Vérifié : tests unitaires ; sur PostgreSQL 16 jetable (Docker) : 6 retraits de 5000 en parallèle sur
  10000 = exactement 2 réservés, 6 envois de la même clé = 1 réservation ; migration montée, descendue,
  remontée. Non vérifié : contre le vrai DiddiPay (tickets 323 et 324 en attente).

### D-092 — Rattrapage des commandes déjà livrées (portefeuille vendeur, lot W7)
- Date : 2026-12-08
- Phase / sous-lot : portefeuille vendeur W7
- Décision : une commande d'exploitation, jamais lancée au démarrage (`python -m app_base.workers.backfill_seller_wallets`,
  simulation par défaut, `--apply` pour écrire), crédite les boutiques pour les commandes livrées avant le
  portefeuille. Elle lit les commandes `DELIVERED`, `DISPUTED` et `CLOSED` ; ne retient que les vraies livraisons
  (`delivered_at` ou étape `DELIVERED` dans l'historique : une commande `CLOSED` après retour ou échec n'en est
  pas une) ; construit une fois le snapshot manquant avec la commission en vigueur au lancement (marqué
  `backfilled`) puis crédite par la même ligne idempotente qu'une livraison en direct : relancer ne crédite rien
  deux fois. Remboursées (`REFUNDED`, `REFUND_PENDING`) ou jamais payées : ignorées. Partiellement remboursées :
  non créditées, listées dans `needs_review` pour décision humaine. Le délai de retenue part de la date de
  livraison : une vieille livraison est créditée en `available`. Une réclamation ouverte n'empêche pas le crédit :
  le blocage des retraits (D-091) la couvre.
- Pourquoi : sans rattrapage, les vendeurs déjà livrés avant le déploiement n'auraient aucun solde.
- Alternatives écartées : rattrapage au démarrage (risque de crédit non voulu, non relisible) ; deviner le montant
  d'une commande partiellement remboursée ; recalculer avec la commission de chaque jour passé (inconnue).
- Source : Utilisateur (rattrapage demandé) ; Agent (à valider) pour le traitement des cas partiels.
- Impact : module `wallet` (`backfill.py`), commande `app_base/workers`, liste paginée des commandes (`list_page`).
- Vérifié : tests unitaires et, sur PostgreSQL 16 jetable (Docker), simulation sans écriture, application
  (12 600 F pour 2 commandes sur 4), relance sans double crédit.

### D-083 — Arborescence alignée sur le squelette de service
- Date : 2026-12-03
- Phase / sous-lot : suite du ticket coord 235 (étape 6 de ADOPTING.md)
- Décision : chaque module suit `domain/entities.py`, `application/{ports,use_cases}.py`,
  `infra/repositories.py`, `presentation/{router,schemas}.py` ; `finance` et `webhooks`
  deviennent des modules ; `core/observability` devient un package ;
  `shared_kernel/contracts/events.py` devient `shared_kernel/events/contracts.py` ;
  `core/outbox.py` devient `shared_kernel/events/outbox.py` ; `workers/outbox_worker.py`
  devient `workers/outbox_publisher.py`. Déplacements purs, sans changement de comportement.
- Pourquoi : suivre le squelette au maximum ; le garde-fou ne voyait pas les fichiers à plat.
- Alternatives écartées : mettre l'outbox pur dans `shared_kernel/infra/events/` (la couche
  application l'importe, ce qui créerait des violations) ; copier tout le squelette
  (observabilité, erreurs, idempotence) en même temps (changement de comportement,
  ticket séparé).
- Source : Utilisateur (« suivre l'exemple du squelette au maximum »).
- Impact : tous les imports. OpenAPI identique, 261 tests, baseline ruff de 13 à 4 erreurs,
  baseline architecture de 1 à 2 lignes (observability lit la corrélation).

### D-093 — Les modules portefeuille et faits Rewards suivent l'architecture du squelette
- Date : 2026-12-08
- Phase / sous-lot : intégration des branches (garde d'architecture de la branche 235 et réorganisation en couches)
- Décision : le portefeuille vendeur (`modules/wallet`) et les faits Rewards (`modules/rewards`) sont rangés en
  `domain / application / infra / presentation`. Le métier n'importe ni `httpx`, ni `sqlalchemy`, ni `fastapi` :
  les erreurs HTTP de DiddiPay et de Rewards passent par une exception du port (`PayoutGatewayError`,
  `RewardsServiceError`), levée par l'adaptateur (`integrations/payout_gateway.py`, `integrations/diddirewards.py`).
  La commande de rattrapage vit dans `workers/` (seul endroit, avec `core/`, où les réglages se lisent).
  Aucune règle de la garde ni de ruff n'a été assouplie ; la baseline n'a pas changé.
- Pourquoi : la garde d'architecture refusait le code neuf (10 erreurs ruff et un test) dès que la branche 235 était fusionnée.
- Alternatives écartées : ajouter des exceptions ou des lignes à la baseline ; ignorer `TID251` pour ces fichiers.
- Source : Utilisateur (« se conformer d'abord à l'architecture en place, c'est absolu ») ; Agent pour l'exécution.
- Impact : modules `wallet`, `rewards`, adaptateurs DiddiPay et Rewards, lifespan, tests (imports, `PayoutGatewayError`).

### D-094 — Résultat des remboursements : événements `diddipay.refund.*.v1` (ticket coord 279)
- Date : 2026-12-09
- Phase / sous-lot : ticket 279 (suite des tickets 253 et 278)
- Décision : le webhook DiddiPay traite `diddipay.refund.succeeded.v1` (règle la commande comme un
  `payment.refunded`), `...failed.v1` (la commande reste `REFUND_PENDING`, marquée `metadata.refund_failed`,
  log `refund.failed`) et ignore `...unknown.v1`. Le remboursement est reconnu par son `refund_id`, sinon par
  le montant demandé sur une commande en attente sans `refund_id` ; en cas d'ambiguïté rien n'est deviné. Un
  événement rejoué est sans effet. La boucle de relecture de 60 s (D-084) reste le filet de sécurité.
- Pourquoi : D-084 supposait que DiddiPay n'envoyait aucun résultat ; il l'envoie déjà, sous d'autres noms
  (ticket 279, vérifié par DiddiPay sur son staging : 8 remboursements, 8 événements livrés puis ignorés).
- Alternatives écartées : obtenir `payment.refunded` de DiddiPay (deux noms pour un même fait, Go et Send
  dépendent des noms actuels) ; demander `refunded_amount` dans l'événement (non nécessaire).
- Source : Utilisateur (suivi des tickets) ; Agent (à valider) pour la reconnaissance par montant.
- Impact : finance (`handle_refund_event`), webhook DiddiPay, guide remboursements. Remplace en partie D-084
  (« DiddiPay n'envoie pas de callback de résultat »).

### D-095 — Retraits : contrat de payout confirmé par DiddiPay (ticket coord 323)
- Date : 2026-12-10
- Phase / sous-lot : portefeuille vendeur, corrections W4 après la réponse de DiddiPay au ticket 323
- Décision : le callback `payout.*` porte la raison d'échec dans `failure_reason` (valeurs stables :
  `insufficient_funds`, `operator_refused`, `invalid_phone`…) : Shop la lit (et garde `failure_code` en repli).
  Les réseaux acceptés pour un bénéficiaire sont `orange`, `mtn` et `moov` : `wave` est retiré, DiddiPay ne
  paie les payouts que par PawaPay (un payout `wave` serait refusé 422). DiddiPay ne prend aucun frais de retrait :
  les frais restent ceux de Shop (D-091).
- Pourquoi : écarts entre mon hypothèse (D-091) et le contrat réel de DiddiPay (`docs/diddipay-payouts-contract-v1.md`).
- Alternatives écartées : garder `wave` et laisser DiddiPay refuser (le vendeur apprendrait l'erreur après coup).
- Source : réponse de DiddiPay au ticket 323 ; l'utilisateur a demandé la correction de la raison d'échec.
- Impact : module wallet (retraits), référence des routes.

### D-096 — Libération des gains retenus (portefeuille vendeur, lot W5)
- Date : 2026-12-10
- Phase / sous-lot : portefeuille vendeur W5
- Décision : quand `DIDDI_SHOP_SELLER_FUNDS_HOLD_HOURS` est supérieur à 0, un gain est crédité en `pending` avec sa
  date de libération (`delivered_at` + délai, dans la ligne). Une boucle (`WALLET_FUNDS_RELEASE_INTERVAL_SECONDS`,
  60 s, 0 coupe) écrit une ligne `order_released` par commande dont la date est passée : `pending` vers
  `available`, pour ce qui reste en `pending` (un remboursement a pu en reprendre une part, D-090). Une
  réclamation ouverte sur la commande garde l'argent retenu ; la boucle le libère dès qu'elle est décidée en
  faveur du vendeur, ou la reprise (W3) le prend dans `pending` si elle l'est pour l'acheteur. Idempotent :
  une seule ligne par commande. Sans date stockée, repli sur la création de la ligne + le délai.
- Pourquoi : c'est la retenue de la V2 sans séquestre chez DiddiPay : le vendeur ne peut retirer qu'après le délai
  et sans litige. Avec un délai de 0 (V1) rien n'est retenu, la boucle n'a rien à faire.
- Alternatives écartées : libérer à la lecture du solde (pas de ligne, pas d'historique) ; un compteur par commande
  dans la table des commandes (couplage avec les commandes).
- Source : Utilisateur (cadrage du portefeuille, délai de retenue variable) ; Agent (à valider) pour le repli.
- Impact : module wallet (`release_due_funds`, `list_pending_orders`, type `order_released`), lifespan, settings.
- Vérifié : tests unitaires ; sur PostgreSQL 16 jetable (Docker), la requête de regroupement ne liste que les
  commandes qui retiennent encore de l'argent, quatre balayages simultanés libèrent chaque commande une fois.

### D-097 — Bonus Rewards crédités dans le portefeuille vendeur (lot W6, décisions D13/D14 de coord)
- Date : 2026-12-10
- Phase / sous-lot : portefeuille vendeur W6 (remplace la limite « actions non traitées » de D-087)
- Décision : une `action` `credit_professional` de Rewards (dans la réponse d'un fait, ou relue par
  `GET .../actions?status=pending` toutes les 60 s, `REWARDS_ACTIONS_INTERVAL_SECONDS`) écrit UNE ligne
  `rewards_bonus` du portefeuille, idempotente par `diddishop:rewards-action:{action_id}`, directement en `available`,
  jamais reprise ; puis Shop confirme à Rewards `POST .../actions/{id}/done` avec `{status: done, reference: <id de la
  ligne>}`. Si la confirmation échoue, l'action revient : le crédit n'est pas refait, la confirmation si. Montant
  invalide, devise autre que XOF ou professionnel sans boutique : `failed` avec une raison (Rewards remet l'action à
  l'état en attente). Le professionnel est le propriétaire des boutiques (`professional_id` du fait `order.paid`) ;
  s'il en a plusieurs, la boutique qui a gagné de l'argent en dernier reçoit le bonus (sinon la première active).
  Un type d'action inconnu est ignoré sans confirmation. Un échec du traitement des actions ne fait jamais revenir
  le fait déjà livré.
- Pourquoi : D13/D14 (coord, 2026-11-25) : chaque service tient le portefeuille de ses professionnels et crédite les
  bonus ; sans cela Rewards redemande les mêmes actions sans fin et les vendeurs ne touchent rien.
- Alternatives écartées : créditer le portefeuille par propriétaire (écarté : un portefeuille par boutique) ;
  confirmer avant d'écrire la ligne ; reprendre un bonus lors d'un remboursement (interdit par la décision de coord).
- Source : décision de coord D13/D14 ; contrat lu dans le code de DiddiRewards (`benefits_adapter.py`) ; Agent (à valider)
  pour le choix de la boutique d'un propriétaire à plusieurs boutiques.
- Impact : module wallet (`rewards_bonus.py`, type `rewards_bonus`), envoi des faits (hook des actions), adaptateur
  Rewards (`pending_actions`, `confirm_action`), lifespan, settings.
- Non vérifié : contre DiddiRewards staging (ticket 320 sans réponse). Le contrat vient de leur code, pas d'un appel réel.

### D-098 — FastAPI épinglé sous 0.166 et installation verrouillée (ticket coord 356)
- Date : 2026-12-10
- Phase / sous-lot : ticket 356 (décision du PM du 2026-12-09)
- Décision : `pyproject.toml` demande `fastapi>=0.115,<0.166`. Le dépôt n'avait ni `uv.lock` ni installation
  verrouillée (l'image faisait `pip install .` et prenait la dernière version : FastAPI 0.166.0 en local) :
  `uv.lock` est créé et commité (FastAPI 0.165.2, Starlette 1.10.0) et les deux images (`Dockerfile`,
  `Dockerfile.test`) installent avec `uv sync --frozen`. `.venv` est ajouté au `.dockerignore`, `uv.lock` à la liste
  autorisée de `Dockerfile.test.dockerignore`. Lever l'épinglage est une décision du PM, jamais d'un dépôt seul.
- Pourquoi : décision du PM (FastAPI 0.166 perdrait le préfixe du routeur dans `scope["route"].path`). Constaté : une
  sonde qui reproduit le middleware de Shop (lecture de la route après la réponse) garde le préfixe avec 0.166.0 comme
  avec 0.165.2 ; Shop ne semble pas touché, l'épinglage est appliqué par règle.
- Alternatives écartées : garder `pip install .` sans verrou ; verrouiller en forçant une montée ou une descente de version.
- Source : PM / utilisateur (décision du 2026-12-09).
- Impact : `pyproject.toml`, `uv.lock`, `Dockerfile`, `Dockerfile.test`, fichiers dockerignore. Aucune ligne de code.
- Vérifié : suite complète dans l'image de test (471 passés, 2 ignorés), image de l'application démarrée (`/health` 200,
  7 routes du portefeuille). Non vérifié : un déploiement réel sur Portainer (à faire par l'utilisateur).

### D-100 — La part du vendeur est visible sur ses commandes (`seller_earnings`)
- Date : 2026-12-10
- Phase / sous-lot : portefeuille vendeur, affichage « vous gagnez X »
- Décision : `OrderResponse` gagne un champ facultatif `seller_earnings` (articles, `commission_bps`, commission, `net_minor`,
  `state` expected / credited / none), calculé depuis le snapshot figé à la création. Il n'est rempli que pour le propriétaire
  de la boutique ; l'acheteur, un opérateur et la liste « mes commandes » de l'acheteur reçoivent `null`. Il est affiché dès
  la création de la commande (état `expected`), pas seulement après la livraison.
- Pourquoi : l'écran des commandes du vendeur ne pouvait pas montrer ce qu'il gagne ; la même réponse sert l'acheteur, qui
  ne doit pas voir la commission.
- Alternatives écartées : une route à part par commande (un appel de plus par ligne de liste) ; ne montrer que les lignes du
  portefeuille après la livraison.
- Source : Utilisateur (option A choisie, 2026-12-10) ; Agent (à valider) pour la règle des états.
- Impact : `core/api_contracts.py`, routeur des commandes, doc des routes. Additif : rien ne casse.
- Limite : un remboursement partiel n'est pas reflété dans ce champ (il est dans le registre du portefeuille).
### D-099 — Les paramètres du portefeuille atteignent enfin le conteneur ; `shop-wallet.env` ; `INTEGRATIONS.md`
- Date : 2026-12-10
- Phase / sous-lot : mise en service du portefeuille vendeur
- Décision : `docker-compose.yml` ne transmet au conteneur que les variables qu'il liste : les 12 réglages ajoutés par
  les lots de travail de fond et du portefeuille (retenue, minimum et frais de retrait, validité du devis, intervalles
  des boucles, expiration des impayés, faits et actions Rewards) n'y figuraient pas, donc les définir dans Portainer
  n'aurait rien changé. Ils sont ajoutés avec leur valeur par défaut. Aucun fichier de valeurs n'est versionné
  (`shop-wallet.env` est ignoré par git : les valeurs et secrets sont injectés par Portainer), et `tests/test_deploy_env.py`
  vérifie que chaque variable du compose est un vrai réglage avec la même valeur par défaut que `Settings`. `INTEGRATIONS.md` est écrit
  (gabarit de coord) à partir du code et des routes publiées.
- Pourquoi : les valeurs par défaut fonctionnaient, mais rien n'était réglable depuis Portainer, ce qui contredit D-085
  (délai variable). Le dépôt n'avait pas d'`INTEGRATIONS.md` alors que les autres services en ont un.
- Alternatives écartées : `env_file` dans le compose (changerait le contrat de déploiement ; Portainer charge déjà le fichier
  des variables) ; ne documenter les variables que dans `configuration.md`.
- Source : Utilisateur (fichier `shop-wallet.env`, `INTEGRATIONS.md`) ; Agent pour le constat sur le compose.
- Impact : `docker-compose.yml`, `.gitignore`, `portainer.env.example`, `tests/test_deploy_env.py`, `INTEGRATIONS.md`, docs.
- Vérifié : `docker compose config` avec le fichier importé résout les nouvelles variables ; le test échoue quand une
  variable manque dans le compose. Non vérifié : un import réel dans Portainer.

### D-101 — Les frais de retrait sont ceux de DiddiPay (ticket 429)
- Date : 2026-12-10
- Phase / sous-lot : portefeuille vendeur, retraits
- Décision : Shop ne calcule plus de frais de retrait. Le réglage `DIDDI_SHOP_SELLER_WITHDRAWAL_FEE_XOF` est supprimé. Le devis
  appelle `GET /payouts/fee-quote` de DiddiPay et affiche `fee` et `net_amount`. Le payout envoie le montant **brut**
  (`amount` = ce qui sort du portefeuille) et `expected_fee` (le frais montré). À la confirmation avec un devis, Shop redemande
  le frais : s'il a changé, `409 WITHDRAWAL_FEE_CHANGED` et rien n'est réservé. Si DiddiPay refuse quand même
  (`PAYOUT_FEE_CHANGED`, `PAYOUT_AMOUNT_BELOW_FEE`), le retrait échoue et le montant entier est rendu. Sans réponse fiable de
  `fee-quote` (erreur, délai, réponse incohérente, DiddiPay non configuré) : `502 WITHDRAWAL_FEE_UNAVAILABLE`, rien n'est
  promis ni réservé. Le minimum de retrait reste à Shop. Le numéro de téléphone suit la règle de DiddiPay (`^\+[1-9]\d{7,14}$`).
- Pourquoi : décision humaine du 2026-12-10 (« comme tout le monde »). Garder un frais propre ferait payer le vendeur deux fois
  dès que DiddiPay fixe un frais pour Shop.
- Alternatives écartées : interrupteur pour garder l'ancien calcul (DiddiSend l'a fait pour déployer avant DiddiPay ; ici le
  portefeuille n'est pas encore ouvert aux vendeurs, un chemin double serait une dette) ; valeur 0 en repli quand `fee-quote`
  n'existe pas (promettrait un montant faux).
- Source : Utilisateur (2026-12-10) ; ticket 429 de DiddiPay.
- Impact : `wallet/application/withdrawals.py`, `ports.py`, `domain/errors.py`, `integrations/diddipay.py`, `payout_gateway.py`,
  `core/settings.py`, `lifespan.py`, `docker-compose.yml`, tests, docs, `INTEGRATIONS.md`. Un retrait créé avant ce changement avec
  un frais non nul ne passerait plus la validation du montant (frais par défaut 0 : aucun cas connu).
- Vérifié : 508 tests, ruff propre. Non vérifié : `fee-quote` réel (la PR #41 de DiddiPay n'est pas déployée), forme exacte des
  corps d'erreur de DiddiPay (lecture de `error.code` ou `code`).

### D-102 — Le vendeur liste les commandes de sa boutique par statut
- Date : 2026-12-10
- Phase / sous-lot : portefeuille vendeur, écran du vendeur
- Décision : `GET /v1/seller/shops/{shop_id}/orders` (propriétaire seulement, 403 sinon), filtre `status` répétable, `limit`,
  `cursor` identique à la liste de l'acheteur, tri du plus récent au plus ancien, chaque commande avec `seller_earnings`.
- Pourquoi : la seule liste côté vendeur était `seller/to-confirm` (commandes à confirmer) : impossible de parcourir les
  commandes livrées ou annulées, donc de relier une ligne du portefeuille à une commande (ticket 424).
- Alternatives écartées : `?shop_id=` sur `/v1/orders` (mélange la vue acheteur et la vue vendeur, `seller_earnings` serait
  conditionnel à un paramètre) ; réutiliser `seller/to-confirm` avec un filtre (route au nom devenu faux, et sans choix de
  boutique).
- Source : Agent, sur demande de l'utilisateur ("2 et ensuite 1").
- Impact : `orders/presentation/router.py`, `main.py`, `docs/api/ROUTE_REFERENCE.md`, `INTEGRATIONS.md`, `tests/test_seller_orders_list.py`.
- Limite connue : le tri et la pagination se font en mémoire après lecture de toutes les commandes de la boutique (comme la
  liste de l'acheteur) ; `created_at` n'est pas une colonne, une pagination SQL demanderait une migration. À revoir si une
  boutique dépasse quelques milliers de commandes.
- Vérifié : 512 tests, ruff propre. Non vérifié : performance sur de gros volumes, PostgreSQL réel (tests en mémoire).


### D-103 — La raison d'un échec d'envoi à Rewards nomme la cause
- Date : 2026-12-11
- Phase / sous-lot : mise en service des faits Rewards
- Décision : `last_error` d'un fait en attente ne contient plus seulement le nom de la classe (`RuntimeError`) : il contient
  la classe, son message et la chaîne des causes réduites à un type et un statut HTTP (`RuntimeError: Unable to acquire
  DiddiFreeID token for diddirewards <- HTTPStatusError 401`). Ni URL ni corps de réponse ne sont stockés.
- Pourquoi : sur staging, un fait est resté 163 tentatives en `pending` ; la table ne disait pas que Shop n'obtenait pas
  de jeton DiddiFreeID pour Rewards, il a fallu lire le code.
- Alternatives écartées : stocker `str(exc)` brut (peut contenir une URL) ; ne rien changer et lire les logs.
- Source : Utilisateur (demande de correctif après la vérification de staging) ; Agent.
- Impact : `app_base/modules/rewards/application/facts.py`, `tests/test_rewards_facts.py`. Aucune migration : la colonne est déjà `Text`.
- Vérifié : ruff propre, 513 tests passés, 2 ignorés. Non vérifié : sur staging.

### D-104 — Une réclamation relue de la base retrouve ses types (ticket 581)
- Date : 2026-12-14
- Phase / sous-lot : correctif des réclamations sur staging
- Décision : `Claim.__post_init__` reconstruit le statut, la décision et les dates à partir du texte stocké, comme `Order`.
- Pourquoi : lue depuis PostgreSQL, la réclamation gardait des textes. La lecture répondait 500, et la décision échouait à
  l'enregistrement, après l'appel de remboursement à DiddiPay. Les tests utilisaient le dépôt en mémoire et ne le voyaient pas.
- Alternatives écartées : convertir dans le dépôt SQL seulement (le domaine accepterait encore des textes).
- Source : Testeur (ticket 581) ; Agent pour la cause.
- Impact : `app_base/modules/claims/domain/entities.py`, `tests/test_claim_persistence.py`. Aucune migration.

## D-105 — `schema_version` des faits Rewards en texte, et renvoi des faits refusés

- Date : 2026-12-14
- Phase / sous-lot : correctif Rewards sur staging (ticket 592)
- Décision : Shop envoie `schema_version: "1"`. La migration `0006` convertit les faits encore en attente et remet en file
  ceux que Rewards a refusés en 422.
- Pourquoi : le protocole demande un texte ; Shop envoyait un nombre et les 10 faits du staging ont été refusés. Le 401
  les empêchait jusque-là d'atteindre la validation. Un fait `failed` n'est jamais renvoyé, et le même `fact_id` ne peut
  pas être remis en file par le code.
- Alternatives écartées : corriger la base à la main (non reproductible sur les autres environnements).
- Source : Agent.
- Impact : `app_base/modules/rewards/application/facts.py`, `alembic/versions/0006_requeue_rewards_facts.py`.

- Suite (2026-12-14) : le premier identifiant de la migration dépassait les 32 caractères de `alembic_version` et a
  empêché l'API de démarrer sur staging. Identifiant raccourci ; `tests/test_migration_revision_ids.py` borne la longueur.

## D-106 — Réponses idempotentes en types JSON

- Date : 2026-12-14
- Phase / sous-lot : ticket 581, retour du testeur
- Décision : la décision de réclamation met en cache la réponse convertie en types JSON ; le stockage idempotent en
  mémoire refuse désormais ce que le stockage SQL ne pourrait pas écrire. Une réclamation déjà ouverte répond
  `CLAIM_ALREADY_OPEN` avant le contrôle du statut de la commande.
- Pourquoi : les dates faisaient échouer l'écriture après l'application de la décision : 500, puis 409 au renvoi.
- Alternatives écartées : convertir dans le dépôt SQL (la réponse rejouée différerait de la première).
- Source : Testeur (ticket 581) ; Agent pour la cause.
- Impact : `modules/admin/presentation/router.py`, `core/idempotency.py`, `modules/finance/application/use_cases.py`.

## D-107 — Preuve de réclamation laissée générique

- Date : 2026-12-15
- Phase / sous-lot : réclamations (ticket 581)
- Décision : Shop ne vérifie pas qu'une photo de preuve a été envoyée pour la commande. Le support juge avec les journaux
  et l'historique, et demande des détails au client (un agent IA pourra le faire).
- Pourquoi : choix du demandeur ; l'argent n'est remboursé qu'après une décision du support.
- Alternatives écartées : retenir dans Shop les fichiers émis par commande.
- Source : Demandeur.
- Impact : aucun.

## D-108 — Métriques Prometheus sur `/metrics`

- Date : 2026-12-15
- Phase / sous-lot : DiddiObserve (ticket 501)
- Décision : `GET /metrics`, protégé par `METRICS_BEARER_TOKEN` (503 sans secret configuré, 401 sinon). Familles du
  standard DiddiObserve §6 : HTTP, appels sortants, tâches de fond, file des faits Rewards, pertes de télémétrie.
- Pourquoi : les faits refusés par Rewards sont restés invisibles des jours ; `diddi_queue_dead_letter` les montre.
- Alternatives écartées : écrire le format Prometheus à la main (`prometheus-client` est ajouté) ; exposer sur
  `/internal/metrics` (le ticket demande `/metrics`, admis par le standard).
- Source : DiddiObserve (ticket 501) ; Agent.
- Impact : `core/metrics.py`, middleware, adaptateurs, tâches de fond, `docker-compose.yml`. Un seul processus : registre
  unique. Aucune migration.

## D-109 — Commandes jamais payées : ni fantômes, ni remboursement

- Date : 2026-12-15
- Phase / sous-lot : commandes bloquées sur staging
- Décision : si la création du paiement échoue, les commandes déjà enregistrées sont annulées ; le balayage annule celles
  qui n'ont pas de panier validé, avec la clé de stock du retour arrière (jamais rendu deux fois). L'annulation d'une
  commande en attente de paiement ne demande un remboursement que si DiddiPay a encaissé : paiement échoué ou annulé →
  rien ; encore ouvert → on attend ; réussi ou inconnu → remboursement, comme avant.
- Pourquoi : 17 commandes restaient ouvertes sans paiement possible, et Shop redemandait chaque minute un remboursement
  refusé.
- Alternatives écartées : ne jamais rembourser une commande `PENDING` (un paiement réussi dont l'avis s'est perdu
  resterait encaissé) ; annuler d'office un paiement « en cours » (ticket 606, DiddiPay).
- Source : Demandeur ; Agent.
- Impact : `modules/checkout/application`, `modules/finance/application/use_cases.py`. Aucune migration.

## D-110 — Produits digitaux, lot 1 : catalogue et dépôt du PDF

- Date : 2026-12-15
- Phase / sous-lot : produits digitaux, lot 1 (`tasks/DIGITAL-PRODUCTS-PLAN-2026-12-14.md`)
- Décision : `Product.kind` et les champs du document sont dans le payload (aucune migration). Shop télécharge et lit le
  fichier avant de l'attacher (signature, taille réelle, sans protection, 500 pages au plus), avec `pypdfium2` dans un
  processus séparé. Un produit digital a un stock à 0 : rien ne peut l'ajouter au panier avant le lot 2. Fonction
  désactivée par défaut (`DIDDI_SHOP_DIGITAL_PRODUCTS_ENABLED=false`).
- Pourquoi : DiddiFiles ne vérifie ni la taille ni le type annoncés ; le fichier vient d'un tiers.
- Alternatives écartées : se fier aux métadonnées ; lire le PDF dans le processus de l'API.
- Source : Demandeur (périmètre et protection) ; Agent.
- Impact : `modules/catalog`, `integrations/diddifiles.py`, `docker-compose.yml`, `pypdfium2`. Dépend du ticket 595 pour
  un dépôt réel.

## D-111 — Produits digitaux, lot 2 : achat et accès

- Date : 2026-12-15
- Phase / sous-lot : produits digitaux, lot 2
- Décision : une commande par couple (boutique, type). Une commande digitale passe de `PAYMENT_PENDING` à `DELIVERED` au
  paiement (refusé au physique), sans devis, sans adresse ni confirmation vendeur. Le crédit vendeur, la date de
  livraison et le fait Rewards suivent comme pour une livraison. L'accès est une ligne `digital_entitlements`, unique par
  (commande, produit), qui fige le fichier acheté ; une reprise toutes les minutes l'accorde si un arrêt a interrompu la
  livraison. Un produit digital s'achète une fois (quantité 1, refus si déjà possédé). Le stock n'est jamais touché.
- Pourquoi : plan `tasks/DIGITAL-PRODUCTS-PLAN-2026-12-14.md`, validé par le demandeur.
- Alternatives écartées : stocker l'identifiant du fichier dans les lignes de commande (renvoyées au client) ; une file
  d'événements pour l'accès (une table et une reprise suffisent).
- Source : Demandeur ; Agent.
- Impact : migration `0007` (colonne `orders.kind`, table `digital_entitlements`), `modules/library`, checkout, panier,
  commandes. Toujours derrière `DIDDI_SHOP_DIGITAL_PRODUCTS_ENABLED`. Les remboursements et la lecture suivent (lots 3, 4).

## D-112 — Produits digitaux, lot 3 : lecteur protégé

- Date : 2026-12-15
- Phase / sous-lot : produits digitaux, lot 3
- Décision : l'acheteur lit des images de pages (WebP, 1800 px au plus) tracées d'un filigrane ; il ne reçoit jamais le
  PDF ni son identifiant. Le droit est vérifié à chaque page ; le document d'un autre, ou d'un acheteur remboursé, répond
  404. 120 pages par minute et par lecteur. Le PDF est copié sur un volume du serveur après contrôle de son empreinte,
  puis rendu avec PDFium et Pillow dans un processus séparé. Le filigrane porte le téléphone de paiement masqué
  (`+22507****00`), la référence de commande et la date : Shop ne connaît pas le nom de l'acheteur. La lecture du support
  ne compte pas comme celle de l'acheteur.
- Pourquoi : demande du demandeur (PDF non téléchargeables) ; plan §2.
- Alternatives écartées : fichier chiffré lu hors ligne et Readium LCP (le fichier serait téléchargé).
- Limites assumées : une photo de l'écran n'est pas empêchée ; le limiteur est propre à un processus (un seul
  actuellement) ; la copie disque n'a pas de purge ; le vendeur n'a pas encore d'aperçu de son propre document.
- Source : Demandeur ; Agent.
- Impact : `modules/library`, `docker-compose.yml` (volume `diddishop-documents`), `Pillow`. Aucune migration.

## D-113 — Produits digitaux, lot 4 : remboursement et lecture vue par le support

- Date : 2026-12-15
- Phase / sous-lot : produits digitaux, lot 4
- Décision : un remboursement total, une fois confirmé, retire l'accès (statut `revoked`) ; le document devient introuvable
  pour l'acheteur et il peut racheter. Un remboursement partiel garde l'accès. `GET /v1/claims/orders/{id}` ajoute
  `document_reading` (première lecture, nombre de pages servies) pour le support et l'administration seulement.
- Pourquoi : plan §3 ; le support juge une réclamation sur un document que l'acheteur a peut-être déjà lu.
- Alternatives écartées : retirer l'accès dès la demande de remboursement (un remboursement refusé aurait privé
  l'acheteur d'un achat valable) ; montrer la lecture au vendeur (donnée sur l'acheteur).
- Source : Demandeur (plan validé) ; Agent.
- Impact : `modules/library`, `orders/application/services.py`, `claims/presentation/router.py`. Aucune migration.

## D-114 — Fiche boutique publique : description, ville, logo ; données privées cachées

- Date : 2026-12-15
- Phase / sous-lot : visiteurs, étape V1 (`tasks/VISITORS-ANALYTICS-PLAN-2026-12-14.md`)
- Décision : `GET /v1/shops/{id}` reste ouvert mais ne donne à un visiteur que `id`, `name`, `status`, `description`, `city`
  et `logo_url`. `owner_id`, l'adresse de retrait et le GPS valent `null` pour lui ; le propriétaire (avec son jeton), le
  support et l'administration les reçoivent. Le logo est un fichier public de DiddiFiles (`diddishop_shop_logo`), joint
  comme une photo de produit ; une adresse de logo introuvable ne fait jamais échouer la fiche.
- Pourquoi : demande du demandeur ; l'adresse et le GPS d'un vendeur étaient lisibles par tous.
- Alternatives écartées : une route séparée pour la fiche privée (deux adresses pour une boutique) ; des champs absents
  plutôt que `null` (les clients générés casseraient moins avec `null`).
- Source : Demandeur ; Agent.
- Impact : `modules/shops`, `ShopResponse` (champs privés devenus facultatifs : changement de contrat à annoncer au
  frontend, ticket 599). Aucune migration (les champs sont dans le payload).

## D-116 — Fusion du panier du visiteur à la connexion

- Date : 2026-12-15
- Phase / sous-lot : visiteurs, étape V3
- Décision : `POST /v1/cart/merge` garde, pour chaque produit, la plus grande des deux quantités sans dépasser le stock ;
  un produit digital une seule fois. Une ligne impossible à garder est listée dans `issues`, jamais une erreur. Le panier
  du visiteur reste sur son appareil (option A) et contient seulement des identifiants et des quantités : les prix viennent
  toujours de Shop. `anonymous_id` est accepté et sans effet jusqu'à l'étape E3.
- Pourquoi : « la plus grande » rend la fusion rejouable sans doubler le panier (un renvoi après une coupure réseau).
- Alternatives écartées : additionner les quantités (un renvoi doublerait) ; panier invité côté serveur (stockage,
  expiration, abus).
- Source : Demandeur ; Agent.
- Impact : `modules/cart`. Aucune migration.
## D-115 — Routes publiques : adresses de photos en mémoire et limite de débit

- Date : 2026-12-15
- Phase / sous-lot : visiteurs, étape V2
- Décision : l'adresse publique d'une photo est demandée une seule fois à DiddiFiles, puis gardée (jusqu'à 10 000), avec
  8 demandes simultanées au plus ; une photo dont l'adresse est illisible est omise sans faire échouer la page. Les
  routes ouvertes coûteuses (liste, fiche et photos des produits, fiche boutique) répondent 429 `RATE_LIMITED` au-delà de
  300 requêtes par minute : par compte si le visiteur est connecté, sinon par adresse. L'adresse vient de `X-Real-IP`
  (posé par le proxy nginx de la plateforme), lue seulement si la requête vient du réseau interne. Une limite absente ne
  coupe pas le catalogue.
- Pourquoi : la liste faisait un appel DiddiFiles par photo ; rien ne freinait un script. Le proxy ne limite rien lui-même
  (vérifié : aucune règle `limit_req`, pas de CDN devant).
- Alternatives écartées : limiter dans le proxy (hors du dépôt, à la main par environnement) ; compter par
  `X-Forwarded-For` (un appelant peut y mettre n'importe quelle adresse).
- Limites assumées : les compteurs sont propres à un processus (un seul aujourd'hui) ; derrière une même adresse mobile
  partagée, 300 par minute est volontairement large ; la liste des produits publiés est encore lue en entier avant d'être
  découpée en pages (à reprendre avec le volume).
- Source : Demandeur (plan visiteurs) ; Agent.
- Impact : `core/rate_limit.py`, `core/client_ip.py`, `core/public_limits.py`, `modules/catalog`, `modules/shops`.
  Aucune migration. Réglage : `DIDDI_SHOP_PUBLIC_REQUESTS_PER_MINUTE`.

## D-117 — Collecte des événements d'usage (étape E1)

- Date : 2026-12-15
- Phase / sous-lot : visiteurs, étape E1
- Décision : `POST /v1/events` reçoit, avec ou sans compte, des lots de 50 événements et 64 Ko au plus. Un type inconnu,
  une date hors plage (7 jours en arrière, 5 minutes en avant) ou un événement déjà reçu est ignoré, jamais une erreur ;
  un format invalide donne 422. Le compte vient du jeton seulement ; un jeton expiré garde les événements sans compte.
  Aucun nom, téléphone, adresse, adresse IP ni texte libre n'est stocké : l'identifiant anonyme aléatoire, des
  informations descriptives de l'appareil (plateforme, versions, modèle, navigateur, langue) et des identifiants de
  produit et de boutique. Achats et remboursements ne sont jamais pris de l'application.
- Pourquoi : plan `tasks/VISITORS-ANALYTICS-PLAN-2026-12-14.md` ; un clic non enregistré est perdu pour toujours.
- Alternatives écartées : une empreinte cachée de l'appareil ; refuser le lot entier pour un type inconnu (l'application
  pourrait alors avancer plus vite que le serveur) ; un identifiant de compte pris du corps.
- Limites assumées : la taille n'est vérifiée que par `Content-Length` (un envoi sans cette en-tête n'est pas borné par
  Shop) ; le compteur d'envois est propre à un processus ; l'identifiant de compte est une donnée pseudonyme à supprimer
  avec les autres à 90 jours (étape E2) ; les règles de consentement ne sont pas vérifiées (avant la production).
- Source : Demandeur ; Agent.
- Impact : `modules/analytics`, table `usage_events` (migration `0008`), `POST /v1/events`. Réglage
  `DIDDI_SHOP_EVENTS_BATCHES_PER_MINUTE`.

## D-118 — Suppression à 90 jours et totaux par article et par jour (étape E2)

- Date : 2026-12-15
- Phase / sous-lot : visiteurs, étape E2
- Décision : une tâche périodique (toutes les heures) recompte les 9 derniers jours (un jour est définitif 8 jours après,
  car l'application peut envoyer un retard de 7 jours), puis supprime les événements bruts reçus il y a plus de 90 jours
  (`DIDDI_SHOP_EVENTS_RETENTION_DAYS`). Les totaux restent : une ligne par jour (UTC) et par article, dans
  `product_day_totals` (affichages, clics, vues de la page, ajouts au panier, débuts de commande, commandes créées,
  unités commandées). Recompter donne le même résultat, donc la tâche peut tourner à tout moment.
  Les commandes viennent du serveur : à la création d'une commande, un événement `order_placed` est écrit par article,
  avec le compte de l'acheteur. Un échec d'écriture ne bloque jamais la commande.
- Pourquoi : plan visiteurs ; le compte de l'acheteur est une donnée pseudonyme qui ne doit pas rester au-delà de 90 jours.
- Alternatives écartées : lire les achats dans les commandes au moment du comptage (les lignes sont dans un champ JSON,
  non filtrable) ; compter à l'argent reçu (l'événement existerait après le paiement, avec une dépendance de plus).
- Limites assumées : « commande créée » n'est pas « payée » (une commande non payée est annulée plus tard et reste
  comptée) ; si le service reste arrêté plus de 80 jours, des jours ne seraient jamais comptés avant la suppression ;
  le comptage lit les événements des 9 jours sans index sur la date (à reprendre avec le volume) ; aucune lecture des
  totaux n'est encore exposée (vendeur ou administration) ; en plusieurs instances, la tâche tourne sur chacune, sans
  conséquence puisqu'elle est répétable.
- Source : Demandeur (plan visiteurs) ; Agent.
- Impact : `modules/analytics` (`retention.py`, `server_events.py`), `modules/checkout` (événement de commande), table
  `product_day_totals` (migration `0009_product_day_totals`). Réglages `DIDDI_SHOP_EVENTS_RETENTION_DAYS`,
  `events_maintenance_interval_seconds`.

## D-119 — Paniers abandonnés et rattachement de l'appareil au compte (étape E3)

- Date : 2026-12-15
- Phase / sous-lot : visiteurs, étape E3
- Décision : un panier est abandonné quand un acheteur a ajouté un article et ne l'a pas commandé dans les 24 heures
  suivantes (`DIDDI_SHOP_CART_ABANDON_HOURS`). L'acheteur est le compte s'il y en a un, sinon l'appareil. Il est compté
  une fois par article et par jour, même s'il l'a ajouté plusieurs fois. Un ajout n'est jugé qu'une fois les 24 heures
  écoulées : le total d'un jour récent monte donc pendant ce délai, puis se fige (le recomptage des 9 jours le corrige).
  Le total est la colonne `abandoned_carts` de `product_day_totals` (migration `0010`).
  Dès qu'un lot arrive avec un compte, les événements envoyés avant la connexion par le même appareil reçoivent ce
  compte (seulement ceux qui n'en ont pas) : un achat fait après la connexion annule alors l'abandon.
- Pourquoi : plan visiteurs ; savoir quels articles sont ajoutés puis laissés, avec ou sans compte.
- Alternatives écartées : une empreinte cachée de l'appareil ; juger l'abandon à la fermeture de l'application ;
  une jointure SQL avec calcul de durée (dépend du moteur) : la comparaison se fait en Python sur les ajouts d'un jour.
- Limites assumées : un visiteur qui achète sans jamais envoyer d'événement après sa connexion reste compté comme
  abandon ; un article acheté plus de 24 h après l'ajout est compté comme abandonné ; « commande créée » n'est pas
  « payée » (D-118) ; les paniers abandonnés par personne (pour relancer) ne sont pas exposés, seuls les totaux par
  article existent ; la relance elle-même n'est pas faite.
- Source : Demandeur (plan visiteurs) ; Agent.
- Impact : `modules/analytics` (domaine, collecteur, dépôt, retention), migration `0010_abandoned_carts`. Réglage
  `DIDDI_SHOP_CART_ABANDON_HOURS`.

## D-120 — Lecture de pages en parallèle : refus net au lieu d'une erreur 500 (ticket 616)

- Date : 2026-12-16
- Phase / sous-lot : produits digitaux, correction
- Décision : (1) un lecteur ne peut avoir que 3 pages en cours en même temps (`MAX_PAGES_AT_ONCE`), les suivantes
  reçoivent 429 tout de suite ; (2) la file d'attente du processus qui dessine les pages est limitée à 8 pages, au-delà
  429 « lecteur occupé » ; (3) le délai de 30 secondes ne compte que le dessin d'une page, plus l'attente de son tour ;
  (4) les avertissements et erreurs de l'application sont toujours écrits sur la sortie du conteneur, avec leur trace.
- Pourquoi : cause trouvée dans le code, pas celle supposée dans le ticket (la base de données n'est pas gardée pendant le
  dessin). Avec 64 demandes à la fois, les pages attendaient leur tour dans le processus unique ; la 30e seconde, l'une
  dépassait le délai, et l'arrêt du processus faisait échouer toutes celles qui attendaient derrière : une rafale de 500.
  Les traces manquaient car l'envoi des journaux vers DiddiObserve donne un gestionnaire propre au journal `diddi_shop` :
  Python n'écrit alors plus rien sur la sortie du conteneur.
- Alternatives écartées : agrandir le nombre de connexions à la base (sans effet) ; plusieurs processus de dessin
  (plus de mémoire, à reprendre avec le volume) ; une file sans limite (la lenteur retombe sur les autres lecteurs).
- Limites assumées : le compte des pages en cours est propre à un processus ; un lecteur qui demande 4 pages d'un coup
  en reçoit une refusée (le client doit les enchaîner).
- Source : testeur (ticket 616) ; Agent.
- Impact : `modules/library` (lecteur, dessin), `core/console_logging.py`. Aucune migration.

## D-121 — Contrat des produits digitaux : codes distincts, interrupteur de vente, auteur des annulations

- Date : 2026-12-16
- Phase / sous-lot : produits digitaux, questions de l'équipe application
- Décision : (1) les lignes de panier portent `kind` et `page_count` ; (2) codes `ALREADY_OWNED`, `DIGITAL_DISABLED`
  et `PDF_UNREADABLE`, toujours en 409 ; (3) interrupteur coupé : plus aucune vente de produit digital (ajout, fusion,
  devis, checkout, publication), la lecture de ce qui est payé reste ouverte ; (4) une commande annulée faute de coursier
  porte `actor: diddisend` au lieu de `buyer`.
- Pourquoi : l'application devait deviner à partir d'un `CONFLICT` générique ; l'interrupteur ne bloquait que la
  création ; l'historique attribuait à l'acheteur une annulation qu'il n'avait pas faite.
- Limites assumées : les produits digitaux publiés restent visibles au catalogue quand la vente est coupée ; les
  anciennes entrées d'historique ne sont pas réécrites.
- Source : équipe application ; Demandeur ; Agent.
- Impact : `modules/cart`, `modules/checkout`, `modules/catalog`, `modules/finance`, `core/errors.py`. Aucune migration.

## D-123 — Routes opérateur : liste des boutiques et fiche d'une boutique (ticket 670)

- Date : 2026-12-18
- Phase / sous-lot : back-office, fiche boutique
- Décision : `GET /v1/admin/shop/shops` (`q`, `status`, `limit`, `offset`) et `GET /v1/admin/shop/shops/{shop_id}` donnent
  `shop_id`, `name`, `status`, `owner_id`, `city` ; la fiche ajoute `members`. Shop ne connaît qu'un propriétaire par
  boutique, donc `members` contient un seul élément, le propriétaire (`role: owner`). Pas de date de création : Shop ne
  la garde pas, et ajouter la colonne demanderait une migration qui laisserait les boutiques existantes vides.
- Pourquoi : DiddiAdmin retrouve lui-même le nom et le téléphone à partir de l'identifiant (DiddiFreeID) ; Shop ne
  donne que les identifiants.
- Limites assumées : le filtre par nom et le découpage se font après lecture, comme le catalogue (à passer en SQL après
  le MVP). Comme les autres routes admin, la route vérifie le type d'acteur (admin, support, service), pas un scope.
- Source : DiddiAdmin (ticket 670) ; Agent.
- Impact : `modules/shops`, `core/business_repositories.py`, `main.py`. Aucune migration.
## D-122 — Le panier se vide à l'achat ; une livraison annulée par Shop s'affiche annulée (tickets 653 et 604)

- Date : 2026-12-18
- Phase / sous-lot : correction
- Décision : (1) au premier `payment.succeeded` d'un checkout, les produits achetés sortent du panier de l'acheteur
  (les autres lignes restent ; un paiement échoué ne touche pas au panier ; un rappel rejoué ne retire pas ce que
  l'acheteur a remis depuis) ; (2) quand Shop annule la livraison chez DiddiSend, sa propre fiche passe à `cancelled` et
  perd le code de remise, sans attendre un événement que DiddiSend n'envoie pas.
- Pourquoi : `CartRepository.clear()` n'était appelé nulle part, l'acheteur pouvait payer deux fois ; la fiche restait
  `requested` avec son code, donc l'acheteur et le support voyaient un coursier en route.
- Limites assumées : le statut `assigned` n'apparaît toujours pas si DiddiSend n'envoie pas l'événement (ticket 604,
  dernière remarque) : à vérifier chez DiddiSend.
- Source : testeur (tickets 653 et 604) ; Agent.
- Impact : `modules/checkout`, `modules/finance`, `core/lifespan.py`. Aucune migration.
