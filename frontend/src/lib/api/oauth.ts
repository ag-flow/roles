import { api } from './client';

export interface AccessRequest {
  client_host: string;
  redirect_host: string;
  username: string;
}

export interface ConnectedApp {
  id: string;
  client_name: string;
  client_id: string;
  created_at: string;
  last_used_at: string | null;
}

/** `query` : les paramètres reçus de l'application, transmis tels quels. */
export async function readAccessRequest(query: string): Promise<AccessRequest> {
  return api<AccessRequest>(`/api/oauth/request?${query}`);
}

export async function answerAccessRequest(query: string, approve: boolean): Promise<{ redirect_to: string }> {
  return api(`/api/oauth/request?${query}`, { method: 'POST', body: JSON.stringify({ approve }) });
}

export async function listConnectedApps(): Promise<ConnectedApp[]> {
  return api<ConnectedApp[]>('/api/oauth/apps');
}

export async function revokeConnectedApp(id: string): Promise<void> {
  return api<void>(`/api/oauth/apps/${id}`, { method: 'DELETE' });
}
