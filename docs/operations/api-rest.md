# Envoyer un travail depuis un programme

Forme exacte des échanges : `docs/contracts/roles-mcp.openapi.json`.

1. Dans « Ma stack › Clés d'API », créer une clé et la copier : elle n'est affichée qu'une fois.
2. Envoyer un lien, de vidéo ou de chaîne. La réponse porte l'`id` du travail :

   ```bash
   curl -X POST https://<site>/api/jobs \
     -H "Authorization: Bearer $ROLES_API_KEY" -H "Content-Type: application/json" \
     -d '{"url": "https://www.youtube.com/watch?v=…"}'
   ```

3. Suivre `GET /api/jobs/{id}` jusqu'à un `status` autre que `in_progress`.
4. Lire chaque transcript : `GET /api/results/{id de la vidéo}`.

## Portée d'une clé

- Elle agit au nom de la personne qui l'a créée : ses travaux, son compte de plateforme, ses résultats.
- Elle n'ouvre ni les secrets, ni les comptes, ni la gestion des clés.
- La supprimer coupe l'accès aussitôt. `PRUNE_USERS` supprime aussi les clés des comptes effacés.
- Désactiver une personne dans Keycloak ne supprime pas ses clés : les retirer aussi.
- Le MCP garde son jeton partagé, et n'accepte pas ces clés.
