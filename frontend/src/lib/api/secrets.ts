import { api } from './client';

export type SecretType =
  | 'openai-whisper'
  | 'deepgram'
  | 'assemblyai'
  | 'speechmatics'
  | 'youtube-cookies'
  | 'instagram-cookies'
  | 'tiktok-cookies';

export type TranscriptionSecretType = Exclude<
  SecretType,
  'youtube-cookies' | 'instagram-cookies' | 'tiktok-cookies'
>;

export type SecretStorage = 'local' | 'wallet';

export type SecretStatus = 'active' | 'invalid' | 'revoked';

export interface Secret {
  id: string;
  secret_type: SecretType;
  label: string;
  storage: SecretStorage;
  wallet_id: string | null;
  status: SecretStatus;
  created_at: string;
}

export const SECRET_TYPE_LABELS: Record<SecretType, string> = {
  'openai-whisper': 'OpenAI Whisper',
  deepgram: 'Deepgram',
  assemblyai: 'AssemblyAI',
  speechmatics: 'Speechmatics',
  'youtube-cookies': 'Cookies YouTube',
  'instagram-cookies': 'Cookies Instagram',
  'tiktok-cookies': 'Cookies TikTok',
};

// Services auxquels le backend sait confier une vidéo (services/transcription/transcriber.py) :
// une clé d'un autre service serait enregistrée comme active et ne servirait jamais.
export const TRANSCRIPTION_SECRET_TYPES: TranscriptionSecretType[] = [
  'assemblyai',
  'deepgram',
  'openai-whisper',
];

// Deepgram et AssemblyAI ne documentent pas l'adresse directe de leur page de clés :
// le lien mène à l'accueil de leur console, plutôt qu'à une adresse devinée.
export const API_KEY_PAGES: Record<TranscriptionSecretType, string> = {
  'openai-whisper': 'https://platform.openai.com/api-keys',
  deepgram: 'https://console.deepgram.com/',
  assemblyai: 'https://www.assemblyai.com/dashboard/home',
  speechmatics: 'https://portal.speechmatics.com/api-keys',
};

export async function listSecrets(secretType?: SecretType): Promise<Secret[]> {
  const qs = secretType ? `?secret_type=${secretType}` : '';
  return api<Secret[]>(`/api/secrets${qs}`);
}

export async function createSecret(body: {
  secret_type: SecretType;
  label: string;
  value: string;
  wallet_id?: string | null;
}): Promise<Secret> {
  return api<Secret>('/api/secrets', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export async function deleteSecret(id: string): Promise<void> {
  await api<void>(`/api/secrets/${id}`, { method: 'DELETE' });
}
