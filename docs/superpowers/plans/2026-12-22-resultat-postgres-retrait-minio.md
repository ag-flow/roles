# Résultat en PostgreSQL et retrait de MinIO — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** le transcript est stocké dans PostgreSQL et lu par id (REST et MCP) ; MinIO et le dépôt docflow disparaissent.

**Architecture :** le worker de transcription écrit le JSON pivot dans `transcription_results`, table partitionnée à la journée, dans la **même transaction** que le passage du job à `done` et de l'item à `transcribed`. Le backend crée les partitions à l'avance, supprime celles qui dépassent la rétention, et sert le résultat par id d'item. `transcribed` devient l'état terminal d'un item.

**Tech Stack :** Python 3.12, FastAPI, asyncpg, PostgreSQL 16, FastMCP, APScheduler, pytest.

**Spec :** `docs/specs/v3/00-cadrage-service-de-transcription.md` — décisions 6 (table partitionnée, rétention), 7 (lecture simple), 8 (MCP et REST), 9 (docflow sort), 10 (MinIO tombe).

## Décisions de l'architecte (2026-12-22)

- Le résultat est le **JSON pivot complet**, en `jsonb`.
- La rétention est **paramétrable** : `RESULT_RETENTION_DAYS`, défaut **30**.
- MinIO est retiré **avant** le déploiement sur Komodo.

## Périmètre : ce que ce plan ne fait PAS

- La soumission V3, l'id maître, le webhook et le veilleur : questions encore ouvertes dans le cadrage. La lecture créée ici porte sur **un item vidéo**, elle ne préjuge pas de la forme du pooling d'un maître.
- `list_discovered` / `select_items` : retrait décidé en V3, sans lien avec MinIO.
- BUG-01, BUG-02 et le nom des images : plan suivant, préalable au déploiement Komodo.
- Le provider `faster-whisper` et `docker-compose.pve2.yml` restent ; seules leurs variables MinIO partent.

## Ruptures de contrat (assumées par la V3)

- `roles__get_corpus` est **supprimé**, remplacé par `roles__get_result`.
- `roles__submit_acquisition` perd `docflow_target`.
- `counts.deposited` disparaît de `roles__request_status` et `roles__list_requests` ; `deposited_kept` devient `transcribed_kept` dans `roles__cancel_request`.

## Global Constraints

- Branche `dev` uniquement ; commits en français, conventionnels, poussés sur `dev`.
- Python 3.12, `from __future__ import annotations`, annotations partout ; `async` partout, aucun I/O bloquant dans une coroutine.
- `structlog`, jamais `print()` ; ni secret ni contenu de transcript dans un journal.
- Migrations numérotées et immuables ; dernière existante : `0013`.
- Requêtes paramétrées, aucune f-string SQL. Les noms de partitions sont construits **en base** par `format('%I')`.
- `tenant_id` sur toute table et dans tout filtre de lecture.
- Bornes de partition et calculs de jour en **UTC**.
- Fichiers de 300 lignes maximum.
- `uv run ruff check` et `uv run pytest` passent à chaque commit (backend : `src/ tests/` ; worker : `worker/ tests/`).
- **Aucun déploiement avant la fin de la tâche 5** : entre les tâches 3 et 4, le transcript n'est lu par personne.

## Review Focus

1. **Backend arrêté plusieurs jours, aucune partition pour aujourd'hui** → le worker écrit quand même (partition par défaut) ; une transcription payée n'est jamais perdue. → tâche 1.
2. **Caractère `\u0000` ou nombre `NaN` dans le pivot** → refusés par `jsonb` ; ils sont neutralisés avant écriture, le job n'échoue pas. → tâche 4.
3. **Job annulé pendant la transcription** → aucun résultat écrit, le job reste `cancelled`. → tâche 4.
4. **Résultat au-delà de la rétention, partition pas encore supprimée** → déjà annoncé expiré : « pas une seconde de plus ». → tâche 2.
5. **`.env` existant portant encore `MINIO_*` / `DEPOSIT_*`** → `Settings` est en `extra="forbid"` : le script de déploiement retire ces clefs, sinon le backend refuse de démarrer. → tâche 5.

---

### Task 1 : table de résultat, partitions et rétention

**Files:**
- Create: `migrations/0014_transcription_results.sql`
- Create: `backend/src/role_builder/db_helpers/transcription_results.py`
- Create: `backend/src/role_builder/services/result_retention.py`
- Modify: `backend/src/role_builder/config.py`, `backend/src/role_builder/services/scheduler.py`, `backend/src/role_builder/main.py`
- Modify: `.env.example`, `docker-compose-dev.yml` (`RESULT_RETENTION_DAYS: ${RESULT_RETENTION_DAYS:-30}`), `.github/workflows/test.yml`
- Test: `backend/tests/test_migration_0014.py`, `backend/tests/services/test_result_retention.py`, `backend/tests/test_config.py`, `backend/tests/test_scheduler.py`

**Interfaces — produit :**
- Table `transcription_results(id uuid DEFAULT gen_random_uuid(), source_item_id uuid NOT NULL REFERENCES source_items(id) ON DELETE CASCADE, tenant_id uuid NOT NULL, provider text NOT NULL, content jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (id, created_at)) PARTITION BY RANGE (created_at)`, index `(source_item_id, created_at DESC)`, partition `transcription_results_default`.
- `ensure_transcription_results_partition(p_day date) RETURNS boolean` : crée `transcription_results_YYYYMMDD` ; `false` si elle existe déjà **ou** si la partition par défaut contient déjà des lignes de ce jour (PostgreSQL refuserait la création).
- `drop_transcription_results_before(p_cutoff timestamptz) RETURNS integer` : supprime les partitions dont la **borne haute** est ≤ `p_cutoff`, puis les lignes de la partition par défaut antérieures à `p_cutoff` ; retourne le nombre de partitions supprimées.
- `Settings.result_retention_days: int = Field(default=30, ge=1)`
- `async def ensure_partitions(*, today: date, days_ahead: int = 7, pool: asyncpg.Pool) -> int`
- `async def purge_expired_results(*, now: datetime, pool: asyncpg.Pool) -> int`

- [ ] **Step 1 : donner un vrai PostgreSQL à la CI.** Aujourd'hui les tests d'intégration sont **sautés en silence** faute de base. Ajouter aux jobs `backend-tests` et `worker-tests` un service `postgres:16-alpine` avec healthcheck, et `TEST_DATABASE_ADMIN_URL`. Vérifier dans le journal CI que `test_migration_0013.py` est exécuté et non `SKIPPED`. Un test préexistant qui échoue une fois réellement exécuté se corrige ici, ou se signale s'il révèle un défaut hors périmètre.

- [ ] **Step 2 : écrire les tests qui échouent** (`now` et `today` injectés)

```python
async def test_insert_without_daily_partition_lands_in_default(pool): ...
    # tableoid::regclass::text == "transcription_results_default"
async def test_ensure_partition_is_idempotent(pool): ...
    # 1er appel True, 2e appel False, aucune exception
async def test_ensure_partition_skips_day_already_in_default(pool): ...
    # une ligne de ce jour dans default -> False, la ligne est toujours lisible
async def test_purge_drops_only_fully_expired_partitions(pool): ...
    # now = 2026-12-31T12:00Z, rétention 30 -> cutoff 2026-12-01T12:00Z
    # partition 20261130 supprimée ; 20261201 conservée
async def test_purge_deletes_expired_rows_from_default(pool): ...
async def test_retention_is_configurable(pool, monkeypatch): ...
    # result_retention_days = 7 -> cutoff à J-7
async def test_migration_0014_moves_deposit_statuses_to_transcribed(pool): ...
    # 'depositing' et 'deposited' -> 'transcribed'
def test_retention_below_one_day_is_refused(): ...
    # RESULT_RETENTION_DAYS=0 -> ValidationError
```

- [ ] **Step 3 :** `cd backend && uv run pytest tests/test_migration_0014.py tests/services/test_result_retention.py tests/test_config.py -v` → FAIL (table et module absents), pas SKIPPED.
- [ ] **Step 4 : écrire la migration `0014`** : table, index, partition par défaut, deux fonctions, création des partitions de J à J+7, conversion des statuts. Vérifier sur base vierge **et** sur base existante.
- [ ] **Step 5 : implémenter le réglage et `result_retention.py`.** `purge_expired_results` calcule `now - timedelta(days=settings.result_retention_days)` et ne journalise que s'il a supprimé quelque chose (`result_retention.partitions_dropped`, `dropped`, `retention_days`).
- [ ] **Step 6 : brancher.** `main.py` appelle `ensure_partitions` juste après les migrations. Le planificateur gagne le job `maintain_result_partitions`, chaque jour à 03:30 UTC : `ensure_partitions` puis `purge_expired_results`, chacun dans son `try` pour que l'échec de l'un n'empêche pas l'autre.
- [ ] **Step 7 :** `uv run pytest -v && uv run ruff check src/ tests/` → PASS.
- [ ] **Step 8 :** `git commit -m "feat(db): table de résultat partitionnée à la journée et rétention paramétrable"`

---

### Task 2 : lecture du résultat par id, en REST et en MCP

**Files:**
- Create: `backend/src/role_builder/services/acquisition/result.py`, `backend/src/role_builder/routes/results.py`, `backend/src/role_builder/schemas/results.py`, `backend/src/role_builder/mcp_server/tools/result.py`
- Modify: `backend/src/role_builder/db_helpers/transcription_results.py`, `backend/src/role_builder/mcp_server/server.py`, `backend/src/role_builder/main.py`
- Test: `backend/tests/services/acquisition/test_result.py`, `backend/tests/test_results_route.py`, `backend/tests/mcp_server/test_tool_result.py`

**Interfaces :**
- Consomme : la table et `Settings.result_retention_days` (tâche 1).
- Produit : `async def get_latest_result(source_item_id: UUID, *, tenant_id: UUID, not_before: datetime, pool: asyncpg.Pool) -> dict[str, Any] | None`
- Produit : `async def get_result(item_id: UUID, *, tenant_id: UUID, now: datetime, pool: asyncpg.Pool) -> ItemResult`
- `ItemResult` (Pydantic, `extra="forbid"`) : `item_id: UUID`, `status: Literal["in_progress", "succeeded", "failed"]`, `result: dict[str, Any] | None`, `error: str | None`, `created_at: datetime | None`, `expires_at: datetime | None`.
- `GET /api/results/{item_id}` (authentifié par `get_current_user`, `tenant_id` de l'utilisateur) et tool `roles__get_result(item_id: str)`.

| Situation | Réponse du service | REST | MCP |
|---|---|---|---|
| Item absent, ou d'un autre tenant | `AcquisitionError("UNKNOWN_ITEM")` | 404 | `{"error": …}` |
| Item non terminal | `in_progress` | 200 | objet |
| Item `failed` ou `cancelled` | `failed`, `error` renseigné | 200 | objet |
| `transcribed`, résultat dans la rétention | `succeeded`, pivot dans `result` | 200 | objet |
| `transcribed`, plus de résultat | `AcquisitionError("RESULT_EXPIRED")` | 410 | `{"error": …}` |

Un item d'un autre tenant répond comme un item inconnu : un 403 révélerait son existence. Le MCP utilise `TENANT_ID_DEFAULT`, comme les autres tools.

- [ ] **Step 1 : écrire les tests qui échouent** — un par ligne du tableau en service, en REST et en MCP, plus :

```python
async def test_result_is_readable_twice(pool): ...           # deux lectures identiques
async def test_result_past_retention_is_expired_before_purge(pool): ...
    # created_at = now - 30 j - 1 s, partition présente -> RESULT_EXPIRED
async def test_expires_at_follows_configured_retention(pool, monkeypatch): ...
async def test_latest_result_wins_after_retry(pool): ...
async def test_content_is_an_object_not_a_json_string(pool): ...  # asyncpg rend jsonb en str
def test_route_requires_authentication(client_with_auth): ...     # 401
async def test_malformed_item_id_is_a_business_error_over_mcp(): ...  # INVALID_ITEM_ID
```

- [ ] **Step 2 :** `uv run pytest tests/services/acquisition/test_result.py tests/test_results_route.py tests/mcp_server/test_tool_result.py -v` → FAIL.
- [ ] **Step 3 : implémenter** selon les signatures et le tableau. La règle de rétention vit dans `get_result` seulement ; la route et le tool ne font que traduire.
- [ ] **Step 4 :** mêmes tests, puis suite complète et ruff → PASS.
- [ ] **Step 5 :** `git commit -m "feat(api): lire le résultat d'une transcription par id, en REST et en MCP"`

---

### Task 3 : retrait du dépôt docflow

**Files:**
- Create: `migrations/0015_drop_docflow_deposit.sql`
- Delete: `backend/src/role_builder/services/deposit/`, `backend/src/role_builder/db_helpers/deposit_queue.py`, `backend/src/role_builder/db_helpers/corpus_pull_cursors.py`, `backend/src/role_builder/services/acquisition/corpus.py`, `backend/src/role_builder/mcp_server/tools/corpus.py`
- Delete: `backend/tests/services/deposit/`, `backend/tests/services/acquisition/test_corpus.py`, `backend/tests/mcp_server/test_acceptance_deposit.py`
- Modify (backend) : `main.py`, `config.py`, `mcp_server/server.py`, `mcp_server/tools/{admin,submission}.py`, `services/acquisition/{admin,status,status_shape,submission,request_creation}.py`, `db_helpers/acquisition_requests.py` et leurs tests
- Modify: `.env.example`, `docs/contracts/roles-mcp.openapi.json`
- Test: `backend/tests/test_migration_0015.py`, `backend/tests/services/test_status_shape.py`, `backend/tests/services/acquisition/test_admin.py`, `backend/tests/mcp_server/test_server.py`

**Interfaces — produit :** `transcribed` est l'état terminal de succès d'un item ; `fold_counts` rend `discovered, selected, pending, downloaded, transcribed, failed`.

- [ ] **Step 1 : adapter les tests** : une requête dont tous les items sont `transcribed` est `completed` ; avec un `failed`, `partially_failed` ; `retry_failed` réinsère un `download` pour **tout** item `failed` ; la liste exacte des tools exposés contient `roles__get_result` et plus `roles__get_corpus`. Les scénarios de `test_acceptance_deposit.py` encore valables (parcours complet, reprise après échec) sont réécrits contre `roles__get_result` avant la suppression du fichier.
- [ ] **Step 2 :** lancer ces tests → FAIL.
- [ ] **Step 3 : retirer le code** et les réglages `deposit_*`, `stub_deposit_dir`, `disable_deposit_worker`.
- [ ] **Step 4 : écrire `0015`** : `DROP TABLE IF EXISTS corpus_pull_cursors` ; `DROP COLUMN IF EXISTS` pour `source_items.docflow_doc_id`, `docflow_slug`, `deposited_at` et `acquisition_requests.docflow_target`. Tester sur une base portant des lignes.
- [ ] **Step 5 : réviser le contrat** `roles-mcp.openapi.json` : version `3.0.0`, ruptures listées plus haut, ajout de `GET /api/results/{item_id}`, et retrait de l'invariant « aucun tool ne retourne jamais le contenu », inversé par la décision 9. Mettre à jour l'article correspondant du bloc `documentation` du workspace docflow `roles`.
- [ ] **Step 6 :** `grep -rniE "deposit|docflow|corpus_pull|get_corpus" backend/src .env.example` → aucune ligne. Suite complète et ruff → PASS.
- [ ] **Step 7 :** `git commit -m "feat!: retirer le dépôt docflow, transcribed devient terminal"`

---

### Task 4 : le worker écrit le résultat en base

**Files:**
- Modify: `docker/transcription-worker/worker/{main,db,config,pivot}.py`, `docker/transcription-worker/pyproject.toml`, `docker/transcription-worker/uv.lock`
- Delete: `docker/transcription-worker/worker/minio_client.py`, `docker/transcription-worker/tests/test_minio_client.py`
- Modify: `backend/src/role_builder/services/worker_manager.py` (retirer les trois variables `MINIO_*`), `docker-compose.pve2.yml`
- Test: `docker/transcription-worker/tests/{conftest,test_db,test_main_process_job,test_main_loop}.py`, `docker/transcription-worker/tests/test_store_result_db.py`, `backend/tests/test_worker_manager.py`

**Interfaces :**
- Consomme : `transcription_results` (tâche 1).
- Produit : `async def store_result(job_id: UUID, *, content: dict[str, Any], provider_used: str, cost_estimate_usd: float, cost_actual_usd: float | None, pool: asyncpg.Pool) -> bool` — remplace `mark_job_done` et `update_source_item_to_transcribed`.
- Produit : `def sanitize_for_jsonb(value: Any) -> Any` dans `pivot.py` — retire `\u0000` des chaînes, remplace `NaN` et `±Infinity` par `None`, récursivement.

`store_result` fait tout dans **une** transaction : `UPDATE transcription_jobs … WHERE id = $1 AND status IN ('claimed', 'processing') RETURNING source_item_id, tenant_id` ; si aucune ligne, il retourne `False` sans rien écrire ; sinon `INSERT` du résultat, puis item à `transcribed`.

- [ ] **Step 1 : écrire les tests qui échouent** (`test_store_result_db.py` sur PostgreSQL réel, toutes migrations appliquées)

```python
async def test_store_result_writes_result_job_and_item_together(pool): ...
async def test_failed_insert_leaves_job_and_item_untouched(pool): ...
    # INSERT en échec -> job 'claimed', item inchangé, aucun résultat
async def test_cancelled_job_is_not_overwritten(pool): ...
    # retourne False ; job 'cancelled', aucun résultat
async def test_nul_character_and_nan_are_stored(pool): ...
    # "a\u0000b" -> "ab" ; float("nan") -> None
async def test_audio_is_deleted_only_after_result_is_stored(tmp_path): ...
    # store_result lève -> le fichier audio existe encore
async def test_audio_is_kept_when_job_was_cancelled(tmp_path): ...
    # store_result rend False -> fichier laissé au balayeur, log warning
```

- [ ] **Step 2 :** `cd docker/transcription-worker && uv run pytest -v` → FAIL sur ces tests.
- [ ] **Step 3 : implémenter**, puis retirer `minio` de `pyproject.toml` et relancer `uv lock`.
- [ ] **Step 4 :** suites et ruff du worker **et** du backend → PASS. `grep -rni minio docker/ --include=*.py --include=*.toml --include=*.lock` → aucune ligne active ; un commentaire devenu faux est corrigé.
- [ ] **Step 5 :** `git commit -m "feat(worker): écrire le transcript en base dans une transaction unique"`

---

### Task 5 : retrait complet de MinIO

**Files:**
- Create: `migrations/0016_drop_s3_keys.sql`
- Delete: `backend/src/role_builder/services/minio_client.py`, `backend/tests/test_minio_client.py`, `scripts/init_minio.sh`
- Modify: `backend/pyproject.toml`, `backend/uv.lock`, `backend/src/role_builder/config.py`, `backend/src/role_builder/db_helpers/source_items.py`, `backend/tests/conftest.py` et les tests qui posent `MINIO_*`
- Modify: `docker-compose-dev.yml`, `docker-compose.yml`, `.env.example`, `dev-deploy.sh`, `infra/03-deploy-rolebuilder.sh`
- Modify: `CLAUDE.md`, `README.md`, `docs/specs/v3/00-cadrage-service-de-transcription.md`, `docs/specs/01-data-model.md`, `docs/specs/04-transcription.md`, `docs/operations/ci.md`
- Test: `backend/tests/test_migration_0016.py`, `backend/tests/test_config.py`

- [ ] **Step 1 : écrire les tests qui échouent** : `Settings()` se construit sans aucune variable `MINIO_*` ; `0016` retire `source_items.transcript_s3_key` et `transcription_jobs.result_s3_key` en conservant les lignes.
- [ ] **Step 2 :** `uv run pytest tests/test_config.py tests/test_migration_0016.py -v` → FAIL.
- [ ] **Step 3 : retirer** le client, la dépendance `minio`, les réglages, puis écrire `0016`.
- [ ] **Step 4 : déploiement.** Le compose n'a plus ni service ni volume MinIO. Dans `dev-deploy.sh`, partent la génération des identifiants, les deux ports et le `pull minio`. S'ajoute, avant le build, le retrait des clefs obsolètes du `.env` existant (`MINIO_*`, `DEPOSIT_*`, `STUB_DEPOSIT_DIR`, `DISABLE_DEPOSIT_WORKER`), idempotent, qui journalise les **noms** retirés et jamais les valeurs. Le volume `minio_data` d'une cible existante **n'est pas supprimé** : le script signale sa présence, l'humain décide.
- [ ] **Step 5 : documentation.** Dans le cadrage V3, consigner les deux décisions du 2026-12-22 et retirer « Durée de rétention » et « Ce que contient le résultat » des sujets ouverts. Dans `CLAUDE.md`, retirer `minio` et `init_minio.sh` des commandes et ajouter `RESULT_RETENTION_DAYS`.
- [ ] **Step 6 :** `grep -rniE "minio|s3_key" backend/src backend/pyproject.toml docker scripts infra .env.example docker-compose*.yml` → aucune ligne ; dans `dev-deploy.sh`, seul le nettoyage de l'étape 4 subsiste. `bash -n dev-deploy.sh`, `docker compose -f docker-compose-dev.yml config`, suites complètes et ruff → PASS.
- [ ] **Step 7 :** `git commit -m "feat!: retirer MinIO de la stack"`

---

### Task 6 : validation sur machine de test

Charger la skill `test-machine-deployment` et vérifier ce qu'il y a derrière `test1` avant d'agir.

- [ ] **Step 1 :** pousser sur `dev`, CI verte, tests d'intégration **exécutés** et non sautés.
- [ ] **Step 2 :** `sudo ./dev-deploy.sh dev` sur la machine de test ; lire les journaux réels : migrations `0014` à `0016` appliquées, partitions créées, aucun conteneur MinIO.
- [ ] **Step 3 : épreuve du résultat.** BUG-01 et BUG-02 empêchent encore le parcours depuis une URL. Une base jetable sur la machine reçoit un job et un court fichier audio ; l'image worker réelle le traite, et le résultat est lu par `GET /api/results/{item_id}` puis par `roles__get_result`. Cette épreuve appelle un service de transcription **payant** : demander à l'architecte quelle clé utiliser.
- [ ] **Step 4 :** relancer `dev-deploy.sh` une seconde fois → même résultat, `.env` inchangé.
- [ ] **Step 5 :** consigner ce qui a été vérifié et ce qui ne l'a pas été.

Le parcours complet, d'une URL au transcript, sera prouvé dans le plan suivant (BUG-01, BUG-02, nom des images).
