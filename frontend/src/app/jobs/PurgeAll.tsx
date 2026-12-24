'use client';

import { useState } from 'react';
import { ApiError, describeError } from '@/lib/api/client';
import { purgeJob } from '@/lib/api/jobs';
import type { Job } from '@/lib/api/jobs';
import { keptMessage, purgeAllWarning } from './labels';

/** Purge les travaux affichés dont toutes les vidéos ont réussi : les autres peuvent encore servir. */
export function PurgeAll({ jobs, onPurged }: { jobs: Job[]; onPurged: () => Promise<unknown> }) {
  const [purging, setPurging] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  const done = jobs.filter((job) => job.status === 'succeeded');

  const purge = async () => {
    // Ceux qui ont été montrés et comptés, pas ceux qui finiraient entre-temps.
    if (!window.confirm(purgeAllWarning(done))) return;
    setPurging(true);
    setRefusal(null);
    let kept = 0;
    let reason = '';
    for (const job of done) {
      try {
        await purgeJob(job.id);
      } catch (e) {
        // Déjà purgé ailleurs : c'est ce qui était voulu.
        if (e instanceof ApiError && e.status === 404) continue;
        kept += 1;
        reason = describeError(e);
      }
    }
    if (kept > 0) setRefusal(keptMessage(kept, reason));
    await onPurged();
    setPurging(false);
  };

  if (done.length === 0 && !refusal) return null;
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'flex-end', alignItems: 'center', gap: 12, marginBottom: 10, fontSize: 13 }}>
      {refusal && <span role="alert" style={{ color: '#b91c1c' }}>{refusal}</span>}
      {done.length > 0 && (
        <button
          type="button"
          onClick={() => void purge()}
          disabled={purging}
          style={{ padding: '6px 14px', fontSize: 13, border: '1px solid #fca5a5', borderRadius: 4, color: '#dc2626', background: 'white', cursor: purging ? 'default' : 'pointer' }}
        >
          {purging ? 'Purge…' : done.length > 1 ? `Purger les ${done.length} travaux réussis` : 'Purger le travail réussi'}
        </button>
      )}
    </div>
  );
}
