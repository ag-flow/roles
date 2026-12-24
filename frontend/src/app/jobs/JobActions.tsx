'use client';

import { useState } from 'react';
import { useSWRConfig } from 'swr';
import { describeError } from '@/lib/api/client';
import { retryJob } from '@/lib/api/jobs';
import type { Job } from '@/lib/api/jobs';
import { retryLabel } from './labels';

export function JobActions({ job }: { job: Job }) {
  const { mutate } = useSWRConfig();
  const [sending, setSending] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  const label = retryLabel(job);

  const retry = async () => {
    setSending(true);
    setRefusal(null);
    try {
      await retryJob(job.id);
      await Promise.all([mutate(['jobs']), mutate(['job', job.id])]);
    } catch (e) {
      setRefusal(describeError(e));
    } finally {
      setSending(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 12, marginTop: 10, fontSize: 13 }}>
      {label && (
        <button
          type="button"
          onClick={() => void retry()}
          disabled={sending}
          style={{ padding: '6px 14px', fontSize: 13, border: 'none', borderRadius: 4, color: 'white', background: sending ? '#93b4f5' : '#2563eb', cursor: sending ? 'default' : 'pointer' }}
        >
          {sending ? 'Relance…' : label}
        </button>
      )}
      <a href={job.url} target="_blank" rel="noopener noreferrer">Ouvrir le lien</a>
      {refusal && <span role="alert" style={{ color: '#b91c1c' }}>{refusal}</span>}
    </div>
  );
}
