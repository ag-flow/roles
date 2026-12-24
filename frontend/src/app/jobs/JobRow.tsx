'use client';

import { useState } from 'react';
import useSWR from 'swr';
import { describeError } from '@/lib/api/client';
import { getJob } from '@/lib/api/jobs';
import type { Job } from '@/lib/api/jobs';
import { JobActions } from './JobActions';
import { Transcript } from './Transcript';
import { describeVideo, REFRESH_MS, STATUS_COLORS, STATUS_LABELS, summarize } from './labels';

function JobVideos({ jobId }: { jobId: string }) {
  const { data, error } = useSWR(['job', jobId], () => getJob(jobId), {
    refreshInterval: (latest) => (latest && latest.status !== 'in_progress' ? 0 : REFRESH_MS),
  });

  if (error) return <p style={{ color: '#b91c1c', fontSize: 13 }}>{describeError(error)}</p>;
  if (!data) return <p style={{ color: '#6b7280', fontSize: 13 }}>Chargement…</p>;
  if (data.videos.length === 0) return null;

  return (
    <ul style={{ margin: '10px 0 0', padding: 0, listStyle: 'none', maxHeight: 420, overflowY: 'auto' }}>
      {data.videos.map((video) => (
        <li key={video.id} style={{ padding: '6px 0', borderTop: '1px solid #f3f4f6', fontSize: 13 }}>
          {video.url ? (
            <a href={video.url} target="_blank" rel="noopener noreferrer" style={{ color: '#111827' }}>
              {video.title ?? video.url}
            </a>
          ) : (
            <span>{video.title ?? 'Vidéo sans titre'}</span>
          )}
          <div style={{ color: video.status === 'failed' ? '#b91c1c' : '#6b7280', overflowWrap: 'anywhere' }}>
            {describeVideo(video)}
          </div>
          {video.status === 'succeeded' && <Transcript videoId={video.id} />}
        </li>
      ))}
    </ul>
  );
}

export function JobRow({ job, defaultOpen }: { job: Job; defaultOpen: boolean }) {
  // null = pas encore touché : la ligne suit alors sa position dans la liste.
  const [toggled, setToggled] = useState<boolean | null>(null);
  const open = toggled ?? defaultOpen;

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
          {open ? '▾' : '▸'} {job.title ?? job.url}
        </span>
        <span style={{ color: STATUS_COLORS[job.status], fontWeight: 600, fontSize: 13, whiteSpace: 'nowrap' }}>
          {STATUS_LABELS[job.status]}
        </span>
      </button>
      <div style={{ marginTop: 4, fontSize: 12, color: '#6b7280', overflowWrap: 'anywhere' }}>
        {new Date(job.created_at).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })}
        {' · '}
        {summarize(job)}
      </div>
      {open && (
        <>
          <JobActions job={job} />
          <JobVideos jobId={job.id} />
        </>
      )}
    </li>
  );
}
