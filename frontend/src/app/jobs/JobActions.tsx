'use client';

import { RateLimitEditor } from '@/components/RateLimitEditor';
import { cancelJob, purgeJob, resumeJob, retryJob, setPace } from '@/lib/api/jobs';
import type { Job } from '@/lib/api/jobs';
import { hasPace, isPaused, purgeWarning, retryLabel } from './labels';
import { useJobAction } from './useJobAction';

export function JobActions({ job }: { job: Job }) {
  const { sending, refusal, refresh, run } = useJobAction(job.id);
  const paused = isPaused(job);
  const label = paused ? 'Reprendre' : retryLabel(job);

  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 12, marginTop: 10, fontSize: 13 }}>
      {label && (
        <button
          type="button"
          onClick={() => void run(() => (paused ? resumeJob(job.id) : retryJob(job.id)))}
          disabled={sending}
          style={{ padding: '6px 14px', fontSize: 13, border: 'none', borderRadius: 4, color: 'white', background: sending ? '#93b4f5' : '#2563eb', cursor: sending ? 'default' : 'pointer' }}
        >
          {sending ? 'Envoi…' : label}
        </button>
      )}
      <a href={job.url} target="_blank" rel="noopener noreferrer">Ouvrir le lien</a>
      {job.status === 'in_progress' && (
        <button
          type="button"
          onClick={() => void run(() => cancelJob(job.id))}
          disabled={sending}
          style={{ padding: '6px 14px', fontSize: 13, border: '1px solid #9ca3af', borderRadius: 4, color: '#374151', background: 'white', cursor: sending ? 'default' : 'pointer' }}
        >
          Mettre en pause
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
      {job.status !== 'in_progress' && (
        <button
          type="button"
          onClick={() => window.confirm(purgeWarning(job)) && void run(() => purgeJob(job.id))}
          disabled={sending}
          style={{ padding: '6px 14px', fontSize: 13, border: '1px solid #fca5a5', borderRadius: 4, color: '#dc2626', background: 'white', cursor: sending ? 'default' : 'pointer' }}
        >
          Purger
        </button>
      )}
      {refusal && <span role="alert" style={{ color: '#b91c1c' }}>{refusal}</span>}
    </div>
  );
}
