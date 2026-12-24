'use client';

import { useState } from 'react';
import { describeError } from '@/lib/api/client';
import type { RateLimit } from '@/lib/types';
import { RateLimitFields, toDraft, toRateLimit } from './RateLimitFields';
import type { CountedThing, RateLimitDraft } from './RateLimitFields';

interface Props {
  value: RateLimit;
  onSave: (limit: RateLimit) => Promise<void>;
  counted?: CountedThing;
}

export function RateLimitEditor({ value, onSave, counted }: Props) {
  // null : rien en cours de saisie, l'écran suit la valeur enregistrée.
  const [edited, setEdited] = useState<RateLimitDraft | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const limit = edited && toRateLimit(edited);

  const save = async () => {
    if (!limit) return;
    setSaving(true);
    setError(null);
    try {
      await onSave(limit);
      setEdited(null);
    } catch (e) {
      setError(describeError(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
      <RateLimitFields draft={edited ?? toDraft(value)} onChange={setEdited} counted={counted} />
      {edited !== null && (
        <button
          type="button"
          onClick={() => void save()}
          disabled={saving || limit === null}
          style={{ background: '#2563eb', color: 'white', padding: '4px 10px', borderRadius: 4, border: 'none', cursor: 'pointer', fontSize: 13, opacity: saving || limit === null ? 0.5 : 1 }}
        >
          {saving ? 'Enregistrement…' : 'Enregistrer le rythme'}
        </button>
      )}
      {error !== null && <span role="alert" style={{ color: '#dc2626' }}>{error}</span>}
    </div>
  );
}
