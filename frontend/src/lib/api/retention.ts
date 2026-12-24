import { api } from './client';

export interface Retention {
  /** 0 : l'audio est supprimé dès que son texte est enregistré. */
  audio_done_retention_h: number;
  audio_orphan_retention_h: number;
  result_retention_days: number;
}

export async function getRetention(): Promise<Retention & { can_edit: boolean }> {
  return api('/api/retention');
}

export async function saveRetention(retention: Retention): Promise<void> {
  await api('/api/retention', { method: 'PUT', body: JSON.stringify(retention) });
}
