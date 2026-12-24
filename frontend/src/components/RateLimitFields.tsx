'use client';

import type { RateLimit } from '@/lib/types';

export interface RateLimitDraft {
  enabled: boolean;
  jobs: string;
  every: string;
  unit: number;
}

const UNITS = [
  { seconds: 60, label: 'minutes' },
  { seconds: 3600, label: 'heures' },
  { seconds: 86400, label: 'jours' },
];
// Bornes du backend (schemas/rate_limit.py).
const MAX_JOBS = 1000;
const MAX_PERIOD_S = 30 * 86400;

export function toDraft({ rate_limit_jobs: jobs, rate_limit_period_s: period }: RateLimit): RateLimitDraft {
  if (jobs === null || period === null) return { enabled: false, jobs: '1', every: '5', unit: 60 };
  const unit = [...UNITS].reverse().find((u) => period % u.seconds === 0)?.seconds ?? 60;
  return { enabled: true, jobs: String(jobs), every: String(period / unit), unit };
}

/** Le réglage à enregistrer, ou null si la saisie n'est pas valable. */
export function toRateLimit(draft: RateLimitDraft): RateLimit | null {
  if (!draft.enabled) return { rate_limit_jobs: null, rate_limit_period_s: null };
  const jobs = Number(draft.jobs);
  const period = Number(draft.every) * draft.unit;
  const valid =
    Number.isInteger(jobs) && jobs >= 1 && jobs <= MAX_JOBS &&
    Number.isInteger(period) && period >= 60 && period <= MAX_PERIOD_S;
  return valid ? { rate_limit_jobs: jobs, rate_limit_period_s: period } : null;
}

const FIELD = { padding: '4px 8px', fontSize: 13, border: '1px solid #d1d5db', borderRadius: 4 };

/** Ce que le rythme compte. */
export interface CountedThing {
  countLabel: string;
  unit: string;
  plural: string;
}
const VIDEOS: CountedThing = { countLabel: 'Nombre de vidéos', unit: 'vidéo(s)', plural: 'vidéos' };

interface Props {
  draft: RateLimitDraft;
  onChange: (draft: RateLimitDraft) => void;
  counted?: CountedThing;
}

export function RateLimitFields({ draft, onChange, counted = VIDEOS }: Props) {
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
      <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <input
          type="checkbox"
          checked={draft.enabled}
          onChange={(e) => onChange({ ...draft, enabled: e.target.checked })}
        />
        <span>Limiter le rythme</span>
      </label>
      {draft.enabled && (
        <>
          <input
            type="number" min={1} max={MAX_JOBS} aria-label={counted.countLabel} value={draft.jobs}
            onChange={(e) => onChange({ ...draft, jobs: e.target.value })}
            style={{ ...FIELD, width: 64 }}
          />
          <span>{counted.unit} toutes les</span>
          <input
            type="number" min={1} aria-label="Durée de la période" value={draft.every}
            onChange={(e) => onChange({ ...draft, every: e.target.value })}
            style={{ ...FIELD, width: 64 }}
          />
          <select
            aria-label="Unité de la période" value={draft.unit}
            onChange={(e) => onChange({ ...draft, unit: Number(e.target.value) })}
            style={FIELD}
          >
            {UNITS.map((u) => <option key={u.seconds} value={u.seconds}>{u.label}</option>)}
          </select>
          {toRateLimit(draft) === null && (
            <span role="alert" style={{ color: '#dc2626' }}>
              De 1 à {MAX_JOBS} {counted.plural}, sur 30 jours au plus.
            </span>
          )}
        </>
      )}
    </div>
  );
}
