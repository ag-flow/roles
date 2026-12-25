import { useState } from 'react';
import type { Job, JobVideo } from '@/lib/api/jobs';
import { RetryVideo } from './RetryVideo';
import { TranscriptText } from './TranscriptText';
import { canRetryVideo, describeVideo, videoStyle } from './labels';

const TWO_LINES = { display: '-webkit-box', WebkitBoxOrient: 'vertical', WebkitLineClamp: 2, overflow: 'hidden' } as const;

export function VideoCard({ job, video, account }: { job: Job; video: JobVideo; account?: string }) {
  const [reading, setReading] = useState(false);
  const title = video.title ?? video.url ?? 'Vidéo sans titre';

  return (
    <li
      style={{
        minWidth: 0, padding: '8px 12px', border: '1px solid #e5e7eb', borderRadius: 4, fontSize: 13,
        // Un texte se lit mal dans une colonne étroite : ouvert, il prend toute la ligne.
        gridColumn: reading ? '1 / -1' : undefined,
      }}
    >
      <div title={title} style={{ ...TWO_LINES, overflowWrap: 'anywhere' }}>
        {video.url ? (
          <a href={video.url} target="_blank" rel="noopener noreferrer" style={{ color: '#111827' }}>{title}</a>
        ) : (
          title
        )}
      </div>
      <div style={{ marginTop: 4, overflowWrap: 'anywhere', ...videoStyle(video) }}>
        {describeVideo(video)}
      </div>
      {account && (
        <div style={{ marginTop: 4, overflowWrap: 'anywhere', color: '#6b7280' }}>{`Téléchargement : ${account}`}</div>
      )}
      {canRetryVideo(job, video) && <RetryVideo jobId={job.id} videoId={video.id} />}
      {video.status === 'succeeded' && (
        <button
          type="button"
          aria-expanded={reading}
          onClick={() => setReading(!reading)}
          style={{ marginTop: 4, padding: 0, border: 'none', background: 'none', color: '#2563eb', cursor: 'pointer', fontSize: 13 }}
        >
          {reading ? 'Masquer le texte' : 'Lire le texte'}
        </button>
      )}
      {reading && <TranscriptText videoId={video.id} />}
    </li>
  );
}
