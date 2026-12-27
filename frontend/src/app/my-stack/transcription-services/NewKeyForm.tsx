'use client';

import { API_KEY_PAGES, SECRET_TYPE_LABELS, TRANSCRIPTION_SECRET_TYPES } from '@/lib/api/secrets';
import type { TranscriptionSecretType } from '@/lib/api/secrets';
import { StorageField } from '@/components/StorageField';
import type { StorageChoice } from '@/components/StorageField';
import type { Wallet } from '@/lib/api/wallets';

export interface NewKey {
  service: TranscriptionSecretType;
  value: string;
  storage: StorageChoice;
}

export const EMPTY_KEY: NewKey = { service: 'assemblyai', value: '', storage: null };

interface Props {
  newKey: NewKey;
  wallets: Wallet[] | undefined;
  walletsUnreadable: boolean;
  onChange: (next: NewKey) => void;
}

const FIELD = { width: '100%', padding: '6px 10px', fontSize: 14, border: '1px solid #d1d5db', borderRadius: 4, boxSizing: 'border-box' } as const;
const CAPTION = { display: 'block', marginBottom: 4, fontSize: 13, fontWeight: 500 } as const;

export function NewKeyForm({ newKey, wallets, walletsUnreadable, onChange }: Props) {
  return (
    <div style={{ border: '1px solid #bfdbfe', background: '#eff6ff', borderRadius: 4, padding: 12, marginBottom: 12 }}>
      <label style={{ display: 'block', marginBottom: 6 }}>
        <span style={CAPTION}>Service</span>
        <select
          value={newKey.service}
          onChange={(e) => onChange({ ...newKey, service: e.target.value as TranscriptionSecretType })}
          style={FIELD}
        >
          {TRANSCRIPTION_SECRET_TYPES.map((t) => (
            <option key={t} value={t}>{SECRET_TYPE_LABELS[t]}</option>
          ))}
        </select>
      </label>

      <a
        href={API_KEY_PAGES[newKey.service]}
        target="_blank"
        rel="noopener noreferrer"
        style={{ display: 'inline-block', marginBottom: 12, fontSize: 13, color: '#1d4ed8' }}
      >
        Créer une clé sur le site {SECRET_TYPE_LABELS[newKey.service]} ↗
      </a>

      <label style={{ display: 'block' }}>
        <span style={CAPTION}>Clé API</span>
        <input
          type="password"
          autoComplete="off"
          value={newKey.value}
          onChange={(e) => onChange({ ...newKey, value: e.target.value })}
          style={{ ...FIELD, fontFamily: 'monospace' }}
        />
      </label>

      {wallets?.length !== 0 && (
        <div style={{ marginTop: 12 }}>
          <StorageField
            wallets={wallets}
            unreadable={walletsUnreadable}
            choice={newKey.storage}
            onChange={(storage) => onChange({ ...newKey, storage })}
          />
        </div>
      )}
    </div>
  );
}
