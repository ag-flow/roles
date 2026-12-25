import { retryVideo } from '@/lib/api/jobs';
import { useJobAction } from './useJobAction';

export function RetryVideo({ jobId, videoId }: { jobId: string; videoId: string }) {
  const { sending, refusal, run } = useJobAction(jobId);

  return (
    <>
      <button
        type="button"
        disabled={sending}
        onClick={() => void run(() => retryVideo(jobId, videoId))}
        style={{ marginTop: 6, padding: '3px 10px', fontSize: 13, border: '1px solid #2563eb', borderRadius: 4, color: '#2563eb', background: 'white', cursor: sending ? 'default' : 'pointer' }}
      >
        {sending ? 'Envoi…' : 'Relancer cette vidéo'}
      </button>
      {refusal && <div role="alert" style={{ marginTop: 4, color: '#b91c1c' }}>{refusal}</div>}
    </>
  );
}
