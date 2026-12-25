import { useState } from 'react';
import type { Job, JobVideo } from '@/lib/api/jobs';
import { RetryVideo } from './RetryVideo';
import { TranscriptText } from './TranscriptText';
import { DUPLICATE_COLOR, canRetryVideo, describeVideo, platformLabel, videoStyle } from './labels';

const TWO_LINES = { display: '-webkit-box', WebkitBoxOrient: 'vertical', WebkitLineClamp: 2, overflow: 'hidden' } as const;

export function VideoCard({ job, video, account }: { job: Job; video: JobVideo; account?: string }) {
  const [reading, setReading] = useState(false);
  const { original } = video;
  const duplicate = video.status === 'duplicate';
  // Le texte d'un doublon est celui de la vidéo gardée à sa place.
  const textId = duplicate ? (original?.transcribed ? original.id : null) : video.status === 'succeeded' ? video.id : null;
  const title = video.title ?? video.url ?? 'Vidéo sans titre';

  return (
    <li
      style={{
        minWidth: 0, padding: '8px 12px', borderRadius: 4, fontSize: 13,
        border: duplicate ? `1px dashed ${DUPLICATE_COLOR}` : '1px solid #e5e7eb',
        background: duplicate ? '#f5f3ff' : undefined,
        // Un texte se lit mal dans une colonne étroite : ouvert, il prend toute la ligne.
        gridColumn: reading ? '1 / -1' : undefined,
      }}
    >
      {duplicate && (
        <span style={{ display: 'inline-block', marginBottom: 4, padding: '1px 8px', borderRadius: 10, fontSize: 12, fontWeight: 600, color: 'white', background: DUPLICATE_COLOR }}>
          Doublon
        </span>
      )}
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
      {original && (
        <div style={{ marginTop: 4 }}>
          <a href={original.url} target="_blank" rel="noopener noreferrer" style={{ color: '#2563eb' }}>
            {`Voir la vidéo ${platformLabel(original.platform)}`}
          </a>
        </div>
      )}
      {account && (
        <div style={{ marginTop: 4, overflowWrap: 'anywhere', color: '#6b7280' }}>{`Téléchargement : ${account}`}</div>
      )}
      {canRetryVideo(job, video) && <RetryVideo jobId={job.id} videoId={video.id} label={duplicate ? 'Annuler le doublon' : 'Relancer cette vidéo'} hint={duplicate ? 'La vidéo sera téléchargée et transcrite, avec votre clé' : undefined} />}
      {textId && (
        <button
          type="button"
          aria-expanded={reading}
          onClick={() => setReading(!reading)}
          style={{ display: 'block', marginTop: 4, padding: 0, border: 'none', background: 'none', color: '#2563eb', cursor: 'pointer', fontSize: 13 }}
        >
          {reading ? 'Masquer le texte' : 'Lire le texte'}
        </button>
      )}
      {reading && textId && <TranscriptText videoId={textId} />}
    </li>
  );
}
