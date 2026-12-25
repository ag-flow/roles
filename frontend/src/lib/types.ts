export interface WSEventPayload {
  table: string;
  op: string;
  tenant_id: string;
  id: string;
  status: string;
}

export type WSChannel =
  | 'source_items_changes'
  | 'workers_changes'
  | 'keys_changes';

// ─── Apps menu (cross-modules launcher) ──────────────────────────────────────

export interface AppEntry {
  key: string;
  label: string;
  icon: string;
  url: string;
}

export interface AppsResponse {
  urls: AppEntry[];
}

// ─── My Stack types ───────────────────────────────────────────────────────────

export type CredentialPlatform = 'youtube' | 'instagram' | 'tiktok';
export type CredentialStatus = 'active' | 'expired' | 'invalid' | 'revoked';

export interface UserCredential extends RateLimit {
  id: string;
  platform: CredentialPlatform;
  label: string | null;
  /** Son nom à défaut de libellé ; il ne change pas quand un autre compte est révoqué. */
  number: number;
  status: CredentialStatus;
  last_validated_at: string | null;
  expires_at: string | null;
  paused_until: string | null;
  /** Appels faits depuis l'ajout du compte, dont ceux ratés par sa faute. */
  calls_count: number;
  failed_count: number;
  created_at: string;
}

export interface TestCredentialResult {
  status: string;
  last_validated_at: string | null;
  error: string | null;
}

export type TranscriptionProvider =
  | 'openai-whisper'
  | 'deepgram'
  | 'assemblyai'
  | 'speechmatics';

export type TranscriptionKeyStatus = 'active' | 'low' | 'exhausted' | 'invalid';

export interface TranscriptionKey {
  id: string;
  provider: TranscriptionProvider;
  label: string | null;
  status: TranscriptionKeyStatus;
  priority: number;
  workers_count: number;
  rate_limit_jobs: number | null;
  rate_limit_period_s: number | null;
  monthly_cap_usd: number | null;
  current_month_spend_usd: number;
  current_balance_usd: number | null;
  last_balance_check_at: string | null;
  last_validated_at: string | null;
  created_at: string;
}

export interface TestKeyResult {
  status: string;
  last_validated_at: string | null;
  balance_usd: number | null;
  error: string | null;
}

export interface KeyUsage {
  current_month_spend_usd: number;
  monthly_cap_usd: number | null;
  pct_used: number | null;
  last_balance_check_at: string | null;
  current_balance_usd: number | null;
}

/** Au plus `rate_limit_jobs` vidéos par `rate_limit_period_s` ; nuls : pas de limite. */
export interface RateLimit {
  rate_limit_jobs: number | null;
  rate_limit_period_s: number | null;
}
