"""Application configuration via environment variables."""

from __future__ import annotations

from uuid import UUID

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# UUID stable du tenant unique en MVP mono-user. À retirer quand le multi-tenant
# sera réel (auth + extraction depuis le JWT).
TENANT_ID_DEFAULT = UUID("00000000-0000-0000-0000-000000000001")


class Settings(BaseSettings):
    """Settings loaded from environment variables / .env."""

    # extra="forbid" : une clef inconnue du .env fait ÉCHOUER le démarrage.
    # Alternative écartée : extra="ignore", qui laissait une clef mal
    # orthographiée être avalée en silence — le défaut s'appliquait alors et le
    # symptôme apparaissait loin de sa cause (fail closed, standard sécurité).
    # Conséquence assumée : le .env de la cible est PARTAGÉ avec docker compose,
    # donc les clefs purement compose doivent être déclarées ci-dessous, sinon
    # le backend refuse de démarrer dès qu'il lit ce fichier.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="forbid",
    )

    database_url: str

    log_level: str = "INFO"

    # Téléchargements
    # Nom du service dans le compose. Aucun secret ne l'accompagne : il n'est
    # joignable que depuis le réseau qu'il partage avec le backend.
    downloader_url: str = "http://downloader:8000"
    youtube_cookies_b64: str = ""
    instagram_cookies_b64: str = ""
    tiktok_cookies_b64: str = ""
    max_concurrent_scrapers: int = 5
    disable_orchestrator: bool = False
    disable_ws_relay: bool = False

    # Volume audio, partagé entre le téléchargeur qui l'écrit, le backend qui le
    # balaie et les workers qui le lisent. Chemin DANS les conteneurs.
    audio_volume_dir: str = "/mnt/corpus-audio"
    # Le même volume, côté host : le backend monte les workers dessus. Vide par
    # défaut, volontairement : worker_manager refuse alors de démarrer un worker,
    # qui ne verrait aucun audio.
    audio_volume_host_dir: str = ""
    # Balayeur d'orphelins (tâche 6, cf. services/audio_sweeper.py) : un
    # répertoire monté n'a aucun cycle de vie propre, ce paramètre
    # en tient lieu. Un fichier reste tant qu'un
    # transcription_job encore vivant (pending/claimed/processing) le
    # référence, quel que soit son âge ; sinon il est supprimé après ce
    # délai, pour couvrir le job abandonné, le worker mort ou l'item `failed`
    # définitif que le cas nominal de la tâche 4 ne traite pas.
    audio_orphan_retention_h: int = 48
    # Audio d'une vidéo transcrite, en heures ; 0 : supprimé dès que le texte est
    # enregistré. Ces durées et `result_retention_days` se règlent aussi à l'écran,
    # et l'écran l'emporte (`services/retention_settings.py`).
    audio_done_retention_h: int = Field(default=0, ge=0)
    # Garde disque (tâche 6) : en dessous de ce seuil de Go libres sur
    # audio_volume_dir, l'orchestrateur refuse tout nouveau job plutôt que de
    # remplir le disque en silence.
    audio_min_free_gb: int = 5
    # Période du job périodique de balayage (scheduler.py). Paramétré comme
    # worker_auto_stop_period_s plutôt que codé en dur : une période
    # arbitraire à côté de périodes paramétrées inviterait un « pourquoi
    # celle-ci est différente » que personne ne pourrait trancher.
    audio_sweep_interval_min: int = 60

    # V3 — rétention des résultats de transcription, en jours. Au-delà, le
    # résultat est définitivement supprimé et le retranscrire se paie à
    # nouveau. Plancher à 1 : il doit couvrir l'horizon de rejeu du webhook
    # (8 h 31, cadrage V3), sinon un appelant prévenu tard ne trouverait rien.
    result_retention_days: int = Field(default=30, ge=1)

    # Sprint 3 — Transcription (clés API SaaS, vides = fallback shared)
    openai_api_key: str = ""
    deepgram_api_key: str = ""
    assemblyai_api_key: str = ""
    speechmatics_api_key: str = ""
    # Workers user (provisioning + auto-stop loop interne backend)
    worker_auto_stop_threshold_s: int = 300
    worker_auto_stop_period_s: int = 60
    worker_image_tag: str = "latest"
    ghcr_owner: str = ""
    disable_worker_manager: bool = False
    disable_transcriber: bool = False

    # CORS — origines autorisées (liste séparée par des virgules). Défaut « * »
    # pour le dev ; à restreindre en prod. `allow_credentials` reste désactivé
    # (auth Bearer, pas de cookie) — wildcard + credentials est interdit par la
    # spec Fetch (BUG-39).
    cors_allow_origins: str = "*"


    # Phase A — Auth Keycloak
    keycloak_issuer_url: str = ""
    keycloak_client_id: str = ""
    keycloak_audience: str = ""
    disable_auth: bool = False
    # Adresse du site vue d'Internet, en https. Elle ouvre la connexion de Claude par OAuth ;
    # vide ou en http, celle-ci reste fermée et le MCP n'accepte que les clés d'API.
    public_url: str = ""

    # Sprint 6 — Scheduler périodique (poll balance, reset mensuel)
    disable_scheduler: bool = False

    # Clé Fernet (base64 url-safe, 32 octets) chiffrant les secrets stockés
    # en base : tokens de wallets Harpocrate + secrets storage='local'.
    # Générée par dev-deploy.sh ; vide = les routes wallets/secrets refusent
    # de fonctionner (RuntimeError explicite à la première utilisation).
    secret_encryption_key: str = ""

    # Façade MCP roles__* — session_manager.run() est mono-usage par instance
    # (cf. mcp.server.streamable_http_manager) : désactivé dans les tests, qui
    # recréent un TestClient(app) par test contre le même process (donc le
    # même singleton `mcp`), ce qui violerait ce mono-usage hors production
    # (un seul cycle de lifespan par process réel).
    disable_mcp_server: bool = False

    # Phase 2 — Migrations DB embarquées dans l'image, exécutées au startup.
    # disable_migrations=True dans les tests pour éviter le run au boot.
    disable_migrations: bool = False
    # Override explicite du dossier migrations (sinon /app/migrations en docker
    # ou ../migrations en dev local, cf. main._resolve_migrations_dir).
    migrations_dir: str | None = None

    # Phase 2 — Menu hamburger d'apps cross-modules.
    # Path du apps.json (bind mount /app/apps.json:ro en docker, ../apps.json
    # en dev local). Si le fichier manque ou JSON invalide, la route retourne
    # une liste vide et le menu reste caché.
    apps_file: str | None = None

    # Comptes locaux (docflow globals, « STANDARD — Gestion des utilisateurs ») :
    # le premier inscrit sur une base vide devient admin. Leurs jetons HS256
    # sont acceptés en plus des JWT Keycloak (RS256/JWKS).
    auth_local_enabled: bool = True
    # Signe les jetons locaux, 32 caractères minimum.
    local_admin_secret: str = ""
    # Clef du HMAC des emails. Durable : la changer empêche de reconnaître une
    # personne déjà inscrite par son email.
    email_hash_key: SecretStr = SecretStr("")
    # Vide les comptes au démarrage, une seule fois par valeur (cf.
    # auth.accounts.apply_prune). Vide ou false : rien.
    prune_users: str = ""
    # Durée de vie du JWT local en secondes (défaut 12h).
    local_admin_token_ttl_s: int = 43200

    # --- Clefs du .env partagé qui appartiennent à docker compose, pas au
    # backend. Déclarées UNIQUEMENT pour que extra="forbid" ci-dessus puisse
    # refuser une clef mal orthographiée sans refuser le fichier entier : le
    # code ne les lit jamais ici. Les secrets prennent SecretStr pour ne pas
    # apparaître dans une représentation textuelle du modèle.
    # Y ajouter toute nouvelle variable du compose, sinon le backend ne démarre
    # plus dès qu'un .env la porte.
    postgres_user: str = ""
    postgres_password: SecretStr = SecretStr("")
    postgres_db: str = ""
    postgres_port: int | None = None
    backend_port: int | None = None
    frontend_port: int | None = None
    image_tag: str = ""
    web_file_max_mb: int | None = None
    harpocrate_allow_insecure: str = ""
    keycloak_client_secret: SecretStr = SecretStr("")
    nextauth_secret: SecretStr = SecretStr("")
    nextauth_url: str = ""
    next_public_api_url: str = ""


settings = Settings()  # type: ignore[call-arg]
