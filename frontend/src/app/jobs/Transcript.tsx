'use client';

import { useState } from 'react';
import useSWR from 'swr';
import { describeError } from '@/lib/api/client';
import { getResult } from '@/lib/api/jobs';

function TranscriptText({ videoId }: { videoId: string }) {
  const { data, error } = useSWR(['result', videoId], () => getResult(videoId));

  if (error) return <p style={{ color: '#b91c1c' }}>{describeError(error)}</p>;
  if (!data) return <p style={{ color: '#6b7280' }}>Chargement…</p>;

  const text = (data.result?.segments ?? []).map((s) => s.text.trim()).join(' ').trim();
  return (
    <div style={{ marginTop: 6, padding: '10px 12px', background: '#f9fafb', borderRadius: 4 }}>
      <p style={{ margin: 0, lineHeight: 1.6, maxHeight: 360, overflowY: 'auto', overflowWrap: 'anywhere' }}>
        {text || 'Aucune parole détectée.'}
      </p>
      {data.expires_at && (
        <p style={{ margin: '8px 0 0', fontSize: 12, color: '#6b7280' }}>
          Disponible jusqu’au {new Date(data.expires_at).toLocaleDateString('fr-FR')}
        </p>
      )}
    </div>
  );
}

export function Transcript({ videoId }: { videoId: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        style={{ marginTop: 4, padding: 0, border: 'none', background: 'none', color: '#2563eb', cursor: 'pointer', fontSize: 13 }}
      >
        {open ? 'Masquer le texte' : 'Lire le texte'}
      </button>
      {open && <TranscriptText videoId={videoId} />}
    </>
  );
}
