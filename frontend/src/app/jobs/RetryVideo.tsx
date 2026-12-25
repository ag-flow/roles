import { retryVideo } from '@/lib/api/jobs';
import { useJobAction } from './useJobAction';

export function RetryVideo({ jobId, videoId, label, hint }: { jobId: string; videoId: string; label: string; hint?: string }) {
  const { sending, refusal, run } = useJobAction(jobId);

  return (
    <>
      <button
        type="button"
        title={hint}
        disabled={sending}
        onClick={() => void run(() => retryVideo(jobId, videoId))}
        style={{ marginTop: 6, padding: '3px 10px', fontSize: 13, border: '1px solid #2563eb', borderRadius: 4, color: '#2563eb', background: 'white', cursor: sending ? 'default' : 'pointer' }}
      >
        {sending ? 'Envoi…' : label}
      </button>
      {refusal && <div role="alert" style={{ marginTop: 4, color: '#b91c1c' }}>{refusal}</div>}
    </>
  );
}
