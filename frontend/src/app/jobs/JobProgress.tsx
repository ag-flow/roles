import type { Job } from '@/lib/api/jobs';
import { DUPLICATE_COLOR } from './labels';

/** Part des vidéos finies : en vert celles qui ont leur texte, en violet les doublons, en rouge les échecs. */
export function JobProgress({ job }: { job: Job }) {
  const { total, succeeded, failed, duplicates } = job.counts;
  // Pendant la recherche, le total grandit encore : la barre reculerait.
  if (job.searching || total === 0) return null;
  const percent = (n: number) => (n / total) * 100;
  // Arrondi vers le bas : 100 % veut dire que tout est fini.
  const done = Math.floor(percent(succeeded + failed + duplicates));

  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 10 }}>
      <div
        role="progressbar"
        aria-label="Avancement"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={done}
        style={{ display: 'flex', flex: 1, height: 8, borderRadius: 4, overflow: 'hidden', background: '#e5e7eb' }}
      >
        <div style={{ width: `${percent(succeeded)}%`, background: '#16a34a', transition: 'width 300ms' }} />
        <div style={{ width: `${percent(duplicates)}%`, background: DUPLICATE_COLOR, transition: 'width 300ms' }} />
        <div style={{ width: `${percent(failed)}%`, background: '#dc2626', transition: 'width 300ms' }} />
      </div>
      <span style={{ fontSize: 12, color: '#6b7280', fontVariantNumeric: 'tabular-nums' }}>{done} %</span>
    </div>
  );
}
