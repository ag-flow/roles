'use client';

import { useState } from 'react';
import useSWR from 'swr';
import { accountName } from '@/lib/account-names';
import { describeError } from '@/lib/api/client';
import { listCredentials } from '@/lib/api/credentials';
import { getJob } from '@/lib/api/jobs';
import type { Job } from '@/lib/api/jobs';
import { JobActions } from './JobActions';
import { JobProgress } from './JobProgress';
import { NextDownload } from './NextDownload';
import { VideoCard } from './VideoCard';
import { REFRESH_MS, describeStatus, summarize } from './labels';

function JobVideos({ jobId }: { jobId: string }) {
  const { data, error } = useSWR(['job', jobId], () => getJob(jobId), {
    refreshInterval: (latest) => (latest && latest.status !== 'in_progress' ? 0 : REFRESH_MS),
  });
  // Sans les comptes, la liste reste lisible : seul leur nom manque.
  const { data: accounts } = useSWR(['credentials'], () => listCredentials());

  if (error) return <p style={{ color: '#b91c1c', fontSize: 13 }}>{describeError(error)}</p>;
  if (!data) return <p style={{ color: '#6b7280', fontSize: 13 }}>Chargement…</p>;
  if (data.videos.length === 0) return null;

  const names = new Map(accounts?.map((account) => [account.id, accountName(account)]));

  return (
    <ul
      style={{
        display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 320px), 1fr))', gap: 8,
        // Comble la place qu'un texte ouvert laisse au-dessus de lui.
        gridAutoFlow: 'dense',
        // Défile à part : les travaux suivants restent à portée sous une grosse chaîne.
        maxHeight: '75vh', overflowY: 'auto', margin: '12px 0 0', padding: 0, listStyle: 'none',
      }}
    >
      {data.videos.map((video) => <VideoCard key={video.id} job={data} video={video} account={names.get(video.account_id ?? '')} />)}
    </ul>
  );
}

export function JobRow({ job, defaultOpen }: { job: Job; defaultOpen: boolean }) {
  // null = pas encore touché : la ligne suit alors sa position dans la liste.
  const [toggled, setToggled] = useState<boolean | null>(null);
  const open = toggled ?? defaultOpen;
  const status = describeStatus(job);

  return (
    <li style={{ border: '1px solid #e5e7eb', borderRadius: 6, padding: '10px 14px', marginBottom: 10 }}>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setToggled(!open)}
        style={{
          display: 'flex', width: '100%', justifyContent: 'space-between', gap: 12, padding: 0,
          border: 'none', background: 'none', cursor: 'pointer', textAlign: 'left', font: 'inherit',
        }}
      >
        <span style={{ minWidth: 0, overflowWrap: 'anywhere', fontWeight: 500, fontSize: 14 }}>
          <span aria-hidden style={{ display: 'inline-block', width: 20, fontSize: 18, lineHeight: 1, color: '#2563eb' }}>
            {open ? '▾' : '▸'}
          </span>
          {job.title ?? job.url}
        </span>
        <span style={{ color: status.color, fontWeight: 600, fontSize: 13, whiteSpace: 'nowrap' }}>
          {status.label}
        </span>
      </button>
      <div style={{ marginTop: 4, fontSize: 12, color: '#6b7280', overflowWrap: 'anywhere' }}>
        {new Date(job.created_at).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })}
        {' · '}
        {summarize(job)}
        {job.status === 'in_progress' && job.waiting_for_previous && ' · En attente de la chaîne précédente'}
        {job.status === 'in_progress' && job.next_download_at && (
          <>{' · '}<NextDownload at={job.next_download_at} /></>
        )}
      </div>
      <JobActions job={job} />
      {open ? <JobVideos jobId={job.id} /> : <JobProgress job={job} />}
    </li>
  );
}
