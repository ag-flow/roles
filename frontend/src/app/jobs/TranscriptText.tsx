'use client';

import useSWR from 'swr';
import { describeError } from '@/lib/api/client';
import { getResult } from '@/lib/api/jobs';

export function TranscriptText({ videoId }: { videoId: string }) {
  const { data, error } = useSWR(['result', videoId], () => getResult(videoId));

  if (error) return <p style={{ color: '#b91c1c' }}>{describeError(error)}</p>;
  if (!data) return <p style={{ color: '#6b7280' }}>Chargement…</p>;

  const text = (data.result?.segments ?? []).map((s) => s.text.trim()).join(' ').trim();
  return (
    <div style={{ marginTop: 6, padding: '10px 12px', background: '#f9fafb', borderRadius: 4 }}>
      <p style={{ margin: 0, maxWidth: '100ch', lineHeight: 1.6, maxHeight: '50vh', overflowY: 'auto', overflowWrap: 'anywhere' }}>
        {text || 'Aucune parole détectée.'}
      </p>
      {data.expires_at && (
        <p style={{ margin: '8px 0 0', fontSize: 12, color: '#6b7280' }}>
          Disponible jusqu’au {new Date(data.expires_at).toLocaleDateString('fr-FR')}
          {data.result?.model && ` · Modèle ${data.result.model}`}
        </p>
      )}
    </div>
  );
}
