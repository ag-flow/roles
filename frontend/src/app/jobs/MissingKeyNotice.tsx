'use client';

import Link from 'next/link';
import useSWR from 'swr';
import { isConnected, listKeys } from '@/lib/api/transcription-keys';
import type { TranscriptionKey } from '@/lib/types';

const isUsable = (key: TranscriptionKey) =>
  isConnected(key.provider) &&
  key.status === 'active' &&
  (key.monthly_cap_usd === null || key.current_month_spend_usd < key.monthly_cap_usd);

function explain(keys: TranscriptionKey[]): string {
  const mine = keys.filter((key) => isConnected(key.provider));
  if (mine.length === 0) return 'Aucune clé de transcription utilisable enregistrée.';
  if (mine.some((key) => key.status === 'active')) return 'Le plafond mensuel de vos clés de transcription est atteint.';
  if (mine.some((key) => key.status === 'exhausted')) return 'Vos comptes de transcription n’ont plus de crédit.';
  return 'Vos clés de transcription sont refusées.';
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
