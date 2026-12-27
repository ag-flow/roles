# Envoyer un travail depuis un programme

Forme exacte des échanges : « Ma stack › Clés d'API › Consulter le contrat de l'API », à lire ou à
télécharger (Postman, n8n…). Source : `docs/contracts/roles-mcp.openapi.json`.

1. Dans « Ma stack › Clés d'API », créer une clé et la copier : elle n'est affichée qu'une fois.
2. Envoyer un lien, de vidéo ou de chaîne. La réponse porte l'`id` du travail :

   ```bash
   curl -X POST https://<site>/api/jobs \
     -H "Authorization: Bearer $ROLES_API_KEY" -H "Content-Type: application/json" \
     -d '{"url": "https://www.youtube.com/watch?v=…"}'
   ```

   Le lien direct d'un fichier vidéo hébergé sur un site convient aussi (`.mp4`, `.m4v`, `.mpeg`, `.mpg`,
   `.mov`, `.webm`) : l'adresse du fichier, pas celle de la page. Sa plateforme est `web`. Le fichier doit
   être public et ne pas dépasser 2 Go (`WEB_FILE_MAX_MB`, sur le téléchargeur).
3. Suivre `GET /api/jobs/{id}` jusqu'à un `status` autre que `in_progress`.
4. Lire chaque transcript : `GET /api/results/{id de la vidéo}`.
5. Après un échec, `POST /api/jobs/{id}/retry` relance le lien refusé, ou les seules vidéos en échec.
   `POST /api/jobs/{id}/videos/{id de la vidéo}/retry` n'en relance qu'une, qui passe avant les autres.
6. Pendant la recherche des vidéos d'une chaîne, `searching` vaut `true` et la liste s'allonge : attendre
   `false` avant de la tenir pour complète.
7. `POST /api/jobs/{id}/cancel` met un travail en pause : il devient `failed`, avec `CANCELLED`. Les textes
   déjà obtenus restent lisibles. `POST /api/jobs/{id}/resume` le reprend là où il en était.
8. Une vidéo déjà prise sur un autre réseau est `duplicate` : elle n'est ni téléchargée ni payée. Son texte
   est celui de la vidéo gardée, dont l'id est dans `original` (travail) ou `duplicate_of` (résultat).
   La règle : même personne, même nom de producteur, réseaux différents, durées égales à 3 s près si elles
   sont connues, et soit le même début de titre à moins de 24 h d'écart, soit moins de 10 minutes d'écart,
   durées connues et sans autre vidéo autour. Si la vidéo gardée échoue, sa jumelle prend sa place ; si
   toutes échouent, elles sont `failed`. Le travail n'est `succeeded` qu'une fois le texte de l'original
   obtenu. Relancer un doublon à part (point 5) annule le rapprochement : il est transcrit, à la reprise si
   son travail est en pause.

La transcription est payée par vos clés (AssemblyAI, Deepgram, OpenAI Whisper) enregistrées dans
« Ma stack › Services de transcription ». Elles servent dans l'ordre affiché : la deuxième ne sert que
lorsque les workers, le rythme ou le plafond de la première sont atteints, et ainsi de suite. Sans clé utilisable (absente, refusée, sans crédit ou au plafond mensuel), une
vidéo reste `in_progress` à l'étape `audio_ready` et repart d'elle-même dès qu'une clé convient. Au bout
de 35 jours sans qu'aucune transcription ne démarre, elle passe `failed`.

Une clé peut aussi limiter son rythme (« 1 vidéo toutes les 5 minutes »), sur le même écran : les
vidéos suivantes passent à la clé suivante ou, si toutes sont complètes, attendent à l'étape
`audio_ready`.

Au-delà de 20 audios en attente pour une même personne, ses téléchargements patientent aussi : les
vidéos restent alors à l'étape `waiting`, et repartent à mesure que la file se vide.

Toutes les vidéos d'une chaîne sont prises, une toutes les 5 minutes par défaut. Le rythme se règle
sur le travail ouvert, à l'écran, ou par l'API ; les deux champs à `null` le retirent :

```bash
curl -X PATCH https://<site>/api/jobs/{id} \
  -H "Authorization: Bearer $ROLES_API_KEY" -H "Content-Type: application/json" \
  -d '{"rate_limit_jobs": 2, "rate_limit_period_s": 3600}'
```

Un compte Instagram ne se liste qu'avec un compte Instagram enregistré dans « Ma stack ».

Plusieurs comptes d'un même réseau servent à tour de rôle, celui qui a servi il y a le plus longtemps
d'abord. Après 3 échecs de suite, un compte est mis de côté une heure ; relancer un travail le réessaie
aussitôt. Si aucun compte n'est libre, la vidéo attend.

## Être rappelé à la fin d'un travail

Pour ne pas interroger `GET /api/jobs/{id}` en boucle, donner une adresse à l'envoi, en REST ou en MCP :

```bash
curl -X POST https://<site>/api/jobs \
  -H "Authorization: Bearer $ROLES_API_KEY" -H "Content-Type: application/json" \
  -d '{"url": "https://www.youtube.com/@chaine",
       "callback": {"url": "https://mon-service/fini/{id}",
                    "headers": {"Authorization": "Bearer …"},
                    "hmac_secret": "…"}}'
```

- Seule `callback.url` est obligatoire. `{id}` y est remplacé par l'id du travail.
- L'adresse reçoit un `POST` **vide**, une seule fois pour tout le travail, réussi ou non. Une pause n'est
  pas une fin.
- Répondre **200**, et rien d'autre : un 204 ou une redirection compte comme un échec. L'appel est alors
  refait après 1 minute, puis 2, 4… jusqu'à 256 minutes. Au bout de 10 appels (8 h 31), il est abandonné.
- Le même appel peut arriver deux fois : le traiter sans effet la seconde fois.
- `callback` dans la réponse du travail dit où en est le rappel : `waiting`, `pending`, `sent`, `abandoned`.
- L'adresse, les headers et le secret sont chiffrés, jamais réaffichés, et effacés une fois le rappel reçu
  ou abandonné. Relancer ensuite le travail ne provoque donc pas de nouveau rappel.
- Toute adresse http(s) est acceptée, réseau privé compris : vous êtes responsable de celle que vous donnez.
- En MCP, headers et secret passent dans la conversation de l'agent : préférer un jeton réservé à cet usage.

Avec `hmac_secret`, vérifier la signature, puis refuser un appel trop ancien :

```python
signed = f"{headers['X-Roles-Timestamp']}.{url_appelee}".encode()
attendu = "sha256=" + hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
ok = hmac.compare_digest(attendu, headers["X-Roles-Signature"])
```

`url_appelee` est l'adresse donnée à l'envoi, `{id}` remplacé, et non celle vue derrière un proxy.

## Ordre des téléchargements

Une chaîne part de sa vidéo la plus récente vers la plus ancienne (les Shorts YouTube, sans date, en
dernier). Sur une même plateforme, une chaîne attend que celles soumises avant elle aient lancé tous leurs
téléchargements : `waiting_for_previous` vaut alors `true`. Les plateformes avancent en parallèle, et une
vidéo envoyée ou relancée seule passe devant les chaînes.

## Durées de conservation

« Ma stack › Conservation » règle, pour tout le serveur, combien de temps sont gardés les audios et les
textes ; seul un compte admin peut les changer. Raccourcir la durée des textes avance aussi le `expires_at`
de ceux déjà obtenus.

## Purger un travail

Sur la page des travaux, « Purger » supprime pour toujours un travail fini ou en pause : ses vidéos,
leurs textes et leurs audios. « Purger les travaux réussis » le fait pour tous ceux affichés dont aucune
vidéo n'a échoué. La dépense du mois reste comptée, y compris
pour une transcription déjà demandée que la pause a laissée en plan. Une clé d'API ne peut pas purger.

## Portée d'une clé

- Elle agit au nom de la personne qui l'a créée : ses travaux, son compte de plateforme, ses résultats.
- Elle n'ouvre ni les secrets, ni les comptes, ni la gestion des clés.
- La supprimer coupe l'accès aussitôt. `PRUNE_USERS` supprime aussi les clés des comptes effacés.
- Désactiver une personne dans Keycloak ne supprime pas ses clés : les retirer aussi.
- Elle ouvre aussi le MCP, voir ci-dessous.

## Par le MCP

Mêmes travaux, même clé, à l'adresse `https://<site>/mcp`. Quatre outils :

| Outil | Ce qu'il fait |
|---|---|
| `roles__submit_job` | envoie un lien |
| `roles__get_result` | lit un travail, ou une vidéo, par son id |
| `roles__list_videos` | liste toutes les vidéos envoyées, par producteur puis par plateforme, avec leur état et leur clé ; 100 par page |
| `roles__get_results` | lit les textes de plusieurs clés, par blocs de 10 au plus, avec la date de publication et la légende complète |

Le producteur est le nom du compte, sans `@` et en minuscules. Le même nom sur deux plateformes est
tenu pour un seul producteur. Il reste inconnu pour les vidéos seules de YouTube et d'Instagram
envoyées avant la migration 0029.

Dans Claude Code :

```bash
claude mcp add --transport http roles https://<site>/mcp \
  --header "Authorization: Bearer $ROLES_API_KEY"
```

## Connecter Claude sans clé (OAuth)

1. Dans Claude, ajouter un connecteur personnalisé avec l'adresse `https://<site>/mcp`. Dans
   Claude Code : `claude mcp add --transport http roles https://<site>/mcp`, puis `/mcp`.
2. Se connecter à roles si demandé, puis choisir « Autoriser ».

- L'accès n'ouvre que le MCP, au nom de la personne. Toute autre route répond 403.
- Il se retire dans « Ma stack › Clés d'API », section « Applications autorisées » : coupé aussitôt.
  Sans usage pendant 60 jours, il s'éteint seul.
- Désactiver une personne dans Keycloak ne retire pas ces accès : elle doit les retirer avant, comme
  ses clés.
- Un jeton de rafraîchissement présenté deux fois coupe l'accès, par précaution contre le vol : il
  suffit alors de reconnecter Claude.
- Seules les applications d'identité `https://claude.ai/oauth/…` sont acceptées.
- Il faut un site en `https` (`NEXTAUTH_URL`). Sinon la connexion OAuth est fermée, et seules les
  clés d'API marchent.
