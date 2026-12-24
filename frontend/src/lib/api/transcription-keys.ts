import { api } from './client';
import type {
  KeyUsage,
  TestKeyResult,
  TranscriptionKey,
} from '../types';

export async function listKeys(): Promise<TranscriptionKey[]> {
  return api<TranscriptionKey[]>('/api/transcription-keys');
}

export async function createKey(body: {
  secret_id: string;
  label?: string | null;
  workers_count?: number;
  rate_limit_jobs?: number | null;
  rate_limit_period_s?: number | null;
  is_primary?: boolean;
  is_fallback?: boolean;
}): Promise<TranscriptionKey> {
  return api<TranscriptionKey>('/api/transcription-keys', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export async function updateKey(
  id: string,
  body: {
    workers_count?: number;
    rate_limit_jobs?: number | null;
    rate_limit_period_s?: number | null;
    is_primary?: boolean;
    is_fallback?: boolean;
  },
): Promise<TranscriptionKey> {
  return api<TranscriptionKey>(`/api/transcription-keys/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(body),
  });
}

export async function testKey(id: string): Promise<TestKeyResult> {
  return api<TestKeyResult>(`/api/transcription-keys/${id}/test`, {
    method: 'POST',
  });
}

export async function updateQuota(
  id: string,
  monthlyCap: number | null,
): Promise<TranscriptionKey> {
  return api<TranscriptionKey>(`/api/transcription-keys/${id}/quota`, {
    method: 'PATCH',
    body: JSON.stringify({ monthly_cap_usd: monthlyCap }),
  });
}

export async function resetSpend(id: string): Promise<TranscriptionKey> {
  return api<TranscriptionKey>(`/api/transcription-keys/${id}/reset-spend`, { method: 'POST' });
}

export async function getUsage(id: string): Promise<KeyUsage> {
  return api<KeyUsage>(`/api/transcription-keys/${id}/usage`);
}

export async function deleteKey(id: string): Promise<void> {
  await api<void>(`/api/transcription-keys/${id}`, { method: 'DELETE' });
}
