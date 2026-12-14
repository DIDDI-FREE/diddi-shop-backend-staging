# Visiteurs sans compte et collecte d'événements : plan

Date : 2026-12-14. Hors MVP. DiddiShop sera accessible sur application et sur le web.

## 1. Décisions du demandeur

- Navigation sans connexion ; panier du visiteur gardé sur l'appareil, fusionné à la connexion. Payer exige un compte.
- On veut savoir **ce qui** est abandonné, pas qui. Pas de relance d'un visiteur anonyme.
- Chiffres de l'application approximatifs tolérés au départ. Ventes et argent : serveur seulement.
- Utilisateur connecté : on garde ses paniers et on dresse son profil, pour le relancer plus tard.
- Visiteur : identifiant anonyme et informations de l'appareil. Données brutes supprimées après **3 mois au plus**.

## 2. Ce qui existe

Catégories, produits (recherche, catégorie), fiche, photos, produits d'une boutique et fiche boutique répondent sans
jeton (catégories et liste vérifiées sur staging le 2026-12-14). Le panier répond 401 sans jeton.

## 3. Lot V — Visiteur

| Travail | Détail |
| --- | --- |
| Masquer les données vendeur | `GET /v1/shops/{id}` renvoie à tous `owner_id`, l'adresse de retrait et ses coordonnées. Réservés au propriétaire et au support. Rupture de contrat : à annoncer au frontend. |
| Fusion du panier | `POST /v1/cart/merge` (connecté) : `{lines:[{product_id, quantity}], anonymous_id?}`. Quantité finale = la plus grande des deux, pour qu'un renvoi ne double rien. Les lignes refusées (retiré, épuisé) sont listées sans faire échouer le reste. |
| Limite de débit | routes publiques, par adresse IP. Vérifier d'abord ce que fait le proxy. |
| Photos | une liste appelle DiddiFiles une fois par photo : mettre en cache les adresses publiques. |

## 4. Lot E — Collecte d'événements

Module `analytics` (`domain / application / infra / presentation`), table propre, migration Alembic.

`POST /v1/events`, avec ou sans jeton, réponse 202. 50 événements et 64 Ko au plus par envoi, débit limité.

```json
{
  "anonymous_id": "uuid généré par le client",
  "session_id": "uuid",
  "context": {"platform": "ios|android|web", "app_version": "1.4.0", "os_version": "18.2",
              "device_model": "iPhone15,3", "browser": null, "locale": "fr-CM"},
  "events": [
    {"event_id": "uuid", "type": "cart_add", "occurred_at": "2026-12-14T10:00:00Z",
     "product_id": "…", "quantity": 1, "screen": "product"}
  ]
}
```

- Types : `product_impression`, `product_click`, `product_view`, `cart_add`, `cart_remove`, `cart_quantity`,
  `checkout_start`. Un type inconnu est ignoré. Achats et remboursements viennent du serveur, jamais de ce point d'entrée.
- `event_id` dédoublonne les renvois. L'utilisateur vient du jeton, jamais du corps.
- Aucun nom, téléphone, adresse, texte libre ni adresse IP enregistrés.
- Pas d'empreinte cachée de l'appareil : un identifiant aléatoire, plus les informations descriptives ci-dessus. Le
  modèle exact n'est disponible que dans l'application ; un navigateur ne donne pas le modèle d'un iPhone.
- À la connexion, l'`anonymous_id` est rattaché au compte. Sur un appareil partagé, l'historique peut être mal attribué.

### Conservation

| Donnée | Durée |
| --- | --- |
| Événements bruts et identifiants anonymes | 90 jours, purge automatique |
| Totaux par article et par jour, sans identifiant | sans limite (très petits) |
| Profil et paniers d'un utilisateur connecté | tant que le compte existe, supprimés avec lui (**à confirmer**) |

Ordre de grandeur supposé : 10 000 événements par jour font environ 0,5 Go sur 90 jours, index compris. À mesurer.

## 5. Plus tard (lot S)

- Totaux par article : affichages, clics, vues, ajouts, retraits, paiements commencés, ventes, abandons.
- Abandon : ajouté au panier, sans achat de cet article par la même identité sous 24 h (réglable).
- Écrans dans diddi-admin ; profil utilisateur ; relances par DiddiComms, seulement après accord de l'utilisateur.

## 6. À confirmer avant mise en service

- Règles applicables au consentement et à la vie privée (non vérifiées).
- Quel dépôt contient l'application web de la boutique (ticket 599).
