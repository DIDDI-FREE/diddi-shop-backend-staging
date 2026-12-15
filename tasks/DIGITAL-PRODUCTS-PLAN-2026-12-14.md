# Produits digitaux (PDF protégés) : plan d'implémentation

Date : 2026-12-14. Statut au 2026-12-15 : les quatre lots sont écrits ; lots 1 à 3 en ligne sur le staging, lot 4 à déployer ; fonction désactivée (`DIDDI_SHOP_DIGITAL_PRODUCTS_ENABLED`) ; aperçu vendeur et écrans clients non faits. Les produits digitaux étaient hors MVP (cadrage §1.2).

## 1. Décisions

Validées par le demandeur :

1. PDF seulement, 20 Mo au maximum.
2. Accès sans limite de durée, à la version achetée.
3. Réclamation sous 72 h ; le support voit si le document a été lu.
4. Même commission et même délai avant retrait que pour le physique.
5. Panier mixte autorisé : une commande physique et une commande digitale.
6. **Le PDF n'est pas téléchargeable : protection de type DRM.**

## 2. Protection retenue : lecture en ligne (à confirmer)

Le PDF ne quitte jamais le serveur. Shop transforme chaque page en image, y incruste un filigrane propre à l'acheteur,
et l'application affiche les pages une par une. L'acheteur ne reçoit ni le fichier ni son identifiant.

Ce que cela empêche : télécharger, copier le texte, transmettre le fichier.
Ce que cela n'empêche pas : photographier l'écran, ni faire une capture sur le web. Android peut bloquer les captures,
iOS les détecter seulement. Le filigrane permet de retrouver l'auteur d'une fuite. Aucun DRM ne supprime cette limite.

| Autre voie | Pourquoi pas en V1 |
| --- | --- |
| Fichier chiffré lu hors ligne dans l'application | le fichier est téléchargé ; les clés sont à gérer par appareil |
| Readium LCP (DRM standard) | l'acheteur télécharge un fichier et l'ouvre dans un lecteur compatible ; licence EDRLab |

Conséquence : pas de lecture hors connexion en V1.

## 3. Règles métier

- Un produit est `physical` (défaut) ou `digital`. Le type ne change plus après création.
- Un produit digital n'a pas de stock. Quantité 1. Un acheteur qui le possède déjà ne peut pas le racheter (409).
- Publication impossible sans PDF validé.
- Ni devis DiddiSend, ni frais, ni adresse, ni confirmation vendeur sous 24 h.
- Paiement réussi : la commande passe de `PAYMENT_PENDING` à `DELIVERED`, sans autre étape. Transition refusée au physique.
- Remboursement total : accès retiré. Remboursement partiel : accès conservé. Réclamation ouverte : accès conservé.
- Produit retiré ou boutique suspendue : les acheteurs gardent l'accès.
- Un fichier déjà vendu n'est jamais supprimé ; remplacer le PDF ne touche pas les achats passés.

## 4. Lots

Chaque lot suit le découpage `domain / application / infra / presentation`, avec les tests avant le code. Tout reste
derrière `DIDDI_SHOP_DIGITAL_PRODUCTS_ENABLED=false` jusqu'au lot 4.

### Lot 1 — Produit digital (catalogue)

- `Product.kind`, fichier attaché et fichiers en attente (dans le payload : pas de migration).
- `POST /v1/products` accepte `kind` ; `POST /v1/products/{id}/document/upload-session` ;
  `POST /v1/products/{id}/document`.
- À l'attachement, Shop lit les octets : signature PDF, taille réelle, PDF non chiffré, 500 pages au plus. DiddiFiles ne
  vérifie ni la taille ni le type déclarés.
- Aucune réponse de catalogue ne contient l'identifiant du fichier.
- Terminé quand : un vendeur publie un PDF, et les tests prouvent le refus d'un faux PDF et d'un fichier d'un autre
  vendeur.

### Lot 2 — Achat

- Panier : pas de contrôle de stock pour le digital, quantité 1, refus du rachat.
- Paiement : une commande par couple (boutique, type). Coordonnées de livraison facultatives si tout est digital ; le
  téléphone reste requis pour le paiement.
- Enregistrer `customer_user_id` sur la commande : aujourd'hui les faits Rewards le lisent dans `delivery_request`.
- Sortir les effets de « commande livrée » (date, porte-monnaie, fait Rewards) du module livraison vers un point commun
  appelé par DiddiSend et par le paiement digital.
- Table `digital_entitlements` (commande, produit, acheteur, version du fichier, pages, état, première lecture), unique par
  (commande, produit). Migration Alembic.
- Les trois chemins de confirmation (webhook, réconciliation, expiration) donnent le même résultat, une seule fois.
- Terminé quand : panier mixte testé de bout en bout ; paiement rejoué deux fois = un accès, un crédit vendeur.

### Lot 3 — Lecteur protégé

- `GET /v1/me/library`, `GET /v1/library/{id}`, `GET /v1/library/{id}/pages/{n}` (image).
- Droit vérifié à chaque page. `Cache-Control: no-store`. Limite de débit par acheteur.
- Filigrane : référence de commande, nom, téléphone masqué, date.
- Rendu avec `pypdfium2` et Pillow (licences permissives ; PyMuPDF écarté, AGPL). PDFium n'est pas thread-safe : rendu
  dans un processus dédié, avec délai maximal et taille d'image bornée, car le PDF vient d'un tiers.
- PDF source mis en cache sur un volume du serveur (ajout au `docker-compose.yml`).
- Le vendeur et le support lisent le même document par le même lecteur.
- Terminé quand : les tests prouvent qu'un tiers, un acheteur remboursé et un anonyme sont refusés, et qu'aucune réponse
  ne contient le PDF ni son adresse.

### Lot 4 — Remboursement, réclamation, mise en service

- Retrait de l'accès sur remboursement total.
- La réclamation expose au support la première lecture et le nombre de pages lues.
- Documentation (`INTEGRATIONS.md`, contrats d'API), décisions, activation sur staging.

## 5. Dépendances hors de Shop

| Qui | Quoi | Bloque |
| --- | --- | --- |
| DiddiFiles (ticket 595) | usage privé `diddishop_digital_document` ; confirmer que la porte sans jeton (`SERVICE_KEY`) est fermée | lot 1 ; mise en service |
| Application cliente | écran « Ma bibliothèque » et lecteur page par page, captures bloquées sur Android, détectées sur iOS ; dépôt du PDF côté vendeur | utilisation réelle |
| diddi-admin | affichage de la lecture dans les réclamations | rien |

À confirmer : aucun écran DiddiShop n'a été trouvé dans `diddifree-frontend`. Le ticket du lecteur sera écrit après le
lot 3, une fois le contrat d'API figé, et après réponse sur l'application concernée.

## 6. Risques

- La migration `0006` de la branche `fix/rewards-fact-schema-version` doit être fusionnée avant le lot 2 (`0007`).
- Le rendu consomme du processeur : mesurer sur staging avec un PDF de 500 pages avant d'ouvrir aux vendeurs.
- Contenu contrefait déposé par un vendeur : signalement et retrait existants à étendre au digital (non inclus).
