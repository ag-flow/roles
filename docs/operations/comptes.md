# Comptes locaux

`roles` suit « STANDARD — Gestion des utilisateurs » (docflow `globals`).

## Premier démarrage

Sur une base vide, `/login` demande un identifiant, un email et un mot de passe
(12 caractères minimum). **Le premier inscrit devient admin**, puis ce formulaire
disparaît. D'ici là, toutes les routes sauf `/health` répondent 503.

Le site est public dès son déploiement : créer le compte tout de suite.

## Mot de passe admin perdu

1. Donner à `PRUNE_USERS` une valeur nouvelle, par exemple la date du jour
   (Komodo : environnement de la stack ; ailleurs : `.env`), puis redéployer.
2. Au démarrage, tous les comptes sont effacés et le journal indique leur nombre.
3. Recréer le compte admin. Les données de l'ancien admin lui reviennent.

La même valeur n'efface qu'une fois : l'oublier est sans danger. **Écart
volontaire** avec le standard, où l'application remet elle-même le drapeau à
`false` : sous Komodo, ses paramètres sont hors de sa portée.

## Réglages

| Clé | Rôle |
|---|---|
| `AUTH_LOCAL_ENABLED` | `false` retire l'inscription et la connexion locales. Pris en compte au redéploiement, pas à chaud (second écart, même raison) |
| `LOCAL_ADMIN_SECRET` | Signe les jetons. La changer déconnecte tout le monde |
| `EMAIL_HASH_KEY` | Empreinte des emails, jamais stockés en clair. Durable, à sauvegarder |

La liaison d'un compte local avec Keycloak n'est pas réalisée.
