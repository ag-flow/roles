'use client';

import Link from 'next/link';
import useSWR from 'swr';
import { listKeys } from '@/lib/api/transcription-keys';
import type { TranscriptionKey } from '@/lib/types';

// Seul service branché côté backend (services/transcription/transcriber.py).
const isUsable = (key: TranscriptionKey) =>
  key.provider === 'assemblyai' &&
  key.status === 'active' &&
  (key.monthly_cap_usd === null || key.current_month_spend_usd < key.monthly_cap_usd);

function explain(keys: TranscriptionKey[]): string {
  const mine = keys.filter((key) => key.provider === 'assemblyai');
  if (mine.length === 0) return 'Aucune clé AssemblyAI enregistrée.';
  if (mine.some((key) => key.status === 'active')) return 'Le plafond mensuel de la clé AssemblyAI est atteint.';
  if (mine.some((key) => key.status === 'exhausted')) return 'Le compte AssemblyAI n’a plus de crédit.';
  return 'La clé AssemblyAI est refusée.';
}

export function MissingKeyNotice() {
  // Relue régulièrement : une clé peut être refusée ou épuisée en cours de route.
  const { data: keys } = useSWR(['transcription-keys'], () => listKeys(), { refreshInterval: 15000 });
  if (!keys || keys.some(isUsable)) return null;

  return (
    <p role="status" style={{ margin: '0 0 16px', padding: '10px 14px', background: '#fef3c7', border: '1px solid #fde68a', borderRadius: 4, fontSize: 14 }}>
      {explain(keys)} Les vidéos attendront sans être transcrites.{' '}
      <Link href="/my-stack/transcription-services">Gérer les clés</Link>
    </p>
  );
}
