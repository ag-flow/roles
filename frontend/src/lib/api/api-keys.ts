import { api } from './client';

export interface ApiKey {
  id: string;
  name: string;
  prefix: string;
  created_at: string;
  last_used_at: string | null;
}

export interface CreatedApiKey extends ApiKey {
  key: string;
}

export async function listApiKeys(): Promise<ApiKey[]> {
  return api<ApiKey[]>('/api/api-keys');
}

export async function createApiKey(name: string): Promise<CreatedApiKey> {
  return api<CreatedApiKey>('/api/api-keys', { method: 'POST', body: JSON.stringify({ name }) });
}

export async function deleteApiKey(id: string): Promise<void> {
  return api<void>(`/api/api-keys/${id}`, { method: 'DELETE' });
}
