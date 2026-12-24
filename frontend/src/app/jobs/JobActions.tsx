'use client';

import { useState } from 'react';
import { useSWRConfig } from 'swr';
import { describeError } from '@/lib/api/client';
import { RateLimitEditor } from '@/components/RateLimitEditor';
import { cancelJob, retryJob, setPace } from '@/lib/api/jobs';
import type { Job } from '@/lib/api/jobs';
import { hasPace, retryLabel } from './labels';

export function JobActions({ job }: { job: Job }) {
  const { mutate } = useSWRConfig();
  const [sending, setSending] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  const label = retryLabel(job);

  const refresh = () => Promise.all([mutate(['jobs']), mutate(['job', job.id])]);

  const run = async (action: (id: string) => Promise<Job>) => {
    setSending(true);
    setRefusal(null);
    try {
      await action(job.id);
      await refresh();
    } catch (e) {
      setRefusal(describeError(e));
    } finally {
      setSending(false);
      setConfirming(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 12, marginTop: 10, fontSize: 13 }}>
      {label && (
        <button
          type="button"
          onClick={() => void run(retryJob)}
          disabled={sending}
          style={{ padding: '6px 14px', fontSize: 13, border: 'none', borderRadius: 4, color: 'white', background: sending ? '#93b4f5' : '#2563eb', cursor: sending ? 'default' : 'pointer' }}
        >
          {sending ? 'Relance…' : label}
        </button>
      )}
      <a href={job.url} target="_blank" rel="noopener noreferrer">Ouvrir le lien</a>
      {job.status === 'in_progress' && (
        <button
          type="button"
          // Deux clics : un travail arrêté ne se relance pas, il faut le renvoyer.
          onClick={() => (confirming ? void run(cancelJob) : setConfirming(true))}
          disabled={sending}
          style={{ padding: '6px 14px', fontSize: 13, border: '1px solid #b91c1c', borderRadius: 4, color: '#b91c1c', background: 'white', cursor: sending ? 'default' : 'pointer' }}
        >
          {confirming ? 'Confirmer l’arrêt' : 'Arrêter'}
        </button>
      )}
      {hasPace(job) && (
        <RateLimitEditor
          value={job}
          onSave={async (limit) => {
            await setPace(job.id, limit);
            await refresh();
          }}
        />
      )}
      {refusal && <span role="alert" style={{ color: '#b91c1c' }}>{refusal}</span>}
    </div>
  );
}
