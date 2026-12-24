'use client';

import { useState } from 'react';
import { describeError } from '@/lib/api/client';
import { saveRetention, type Retention } from '@/lib/api/retention';

const HOURS_MAX = 24 * 365;
const FIELDS: { name: keyof Retention; label: string; help: string; unit: string; min: number; max: number }[] = [
  {
    name: 'audio_done_retention_h', label: 'Audio d’une vidéo transcrite', unit: 'heures', min: 0, max: HOURS_MAX,
    help: 'Compté depuis la fin de la transcription. 0 : supprimé tout de suite. Si le disque manque de place, il est supprimé plus tôt.',
  },
  {
    name: 'audio_orphan_retention_h', label: 'Audio d’une vidéo en échec ou en pause', unit: 'heures', min: 1, max: HOURS_MAX,
    help: 'Compté depuis son téléchargement. Ensuite, une reprise le télécharge de nouveau.',
  },
  {
    name: 'result_retention_days', label: 'Texte d’une vidéo', unit: 'jours', min: 1, max: 3650,
    help: 'Passé ce délai, le texte est supprimé définitivement.',
  },
];

interface Props {
  saved: Retention;
  canEdit: boolean;
  onSaved: () => Promise<unknown>;
}

export function RetentionForm({ saved, canEdit, onSaved }: Props) {
  // Seulement ce que la personne a changé : le reste suit la valeur enregistrée.
  const [edited, setEdited] = useState<Partial<Record<keyof Retention, string>>>({});
  const [confirming, setConfirming] = useState(false);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ text: string; failed: boolean } | null>(null);

  const shown = (name: keyof Retention) => edited[name] ?? String(saved[name]);
  const value = (name: keyof Retention) => Number(shown(name));
  const valid = FIELDS.every(({ name, min, max }) => {
    const n = value(name);
    return shown(name).trim() !== '' && Number.isInteger(n) && n >= min && n <= max;
  });
  const changed = FIELDS.some(({ name }) => value(name) !== saved[name]);
  const losesTexts = value('result_retention_days') < saved.result_retention_days;

  const save = async () => {
    if (losesTexts && !confirming) {
      setConfirming(true);
      return;
    }
    setSaving(true);
    setMessage(null);
    try {
      await saveRetention({
        audio_done_retention_h: value('audio_done_retention_h'),
        audio_orphan_retention_h: value('audio_orphan_retention_h'),
        result_retention_days: value('result_retention_days'),
      });
      await onSaved();
      setEdited({});
      setMessage({ text: 'Enregistré.', failed: false });
    } catch (e) {
      setMessage({ text: describeError(e), failed: true });
    } finally {
      setSaving(false);
      setConfirming(false);
    }
  };

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
      style={{ display: 'flex', flexDirection: 'column', gap: 16 }}
    >
      {FIELDS.map(({ name, label, help, unit, min, max }) => (
        <div key={name}>
          <label htmlFor={name} style={{ display: 'block', marginBottom: 4, fontSize: 14, fontWeight: 600 }}>{label}</label>
          <input
            id={name}
            type="number"
            min={min}
            max={max}
            step={1}
            value={shown(name)}
            disabled={!canEdit || saving}
            onChange={(e) => {
              setEdited({ ...edited, [name]: e.target.value });
              setConfirming(false);
              setMessage(null);
            }}
            style={{ width: 110, padding: '6px 10px', fontSize: 14, border: '1px solid #d1d5db', borderRadius: 4 }}
          />{' '}
          <span style={{ fontSize: 14 }}>{unit}</span>
          <div style={{ marginTop: 4, fontSize: 13, color: '#6b7280' }}>{help}</div>
        </div>
      ))}
      {confirming && (
        <p role="alert" style={{ margin: 0, fontSize: 13, color: '#b45309' }}>
          Les textes de plus de {value('result_retention_days')} jours seront supprimés définitivement.
        </p>
      )}
      {canEdit ? (
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <button
            type="submit"
            disabled={!valid || !changed || saving}
            style={{ padding: '8px 14px', fontSize: 13, border: 'none', borderRadius: 4, color: 'white', background: '#2563eb', opacity: !valid || !changed || saving ? 0.5 : 1, cursor: 'pointer' }}
          >
            {confirming ? 'Confirmer' : 'Enregistrer'}
          </button>
          {message && (
            <span role={message.failed ? 'alert' : 'status'} style={{ fontSize: 13, color: message.failed ? '#dc2626' : '#15803d' }}>
              {message.text}
            </span>
          )}
        </div>
      ) : (
        <p style={{ margin: 0, fontSize: 13, color: '#6b7280' }}>Seul un administrateur peut changer ces durées.</p>
      )}
    </form>
  );
}
