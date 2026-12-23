'use client';

import { useState } from 'react';
import useSWR from 'swr';
import { createSecret, SECRET_TYPE_LABELS } from '@/lib/api/secrets';
import type { SecretType } from '@/lib/api/secrets';
import { listWallets } from '@/lib/api/wallets';
import type { CredentialPlatform } from '@/lib/types';
import { CookiesFileInput } from '../social-accounts/CookiesFileInput';
import { CookiesGuide } from '../social-accounts/CookiesGuide';

interface Props {
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}

const TYPE_OPTIONS: SecretType[] = [
  'openai-whisper',
  'deepgram',
  'assemblyai',
  'speechmatics',
  'youtube-cookies',
  'instagram-cookies',
  'tiktok-cookies',
];

const LOCAL_STORAGE_VALUE = 'local';

function isCookiesType(t: SecretType): boolean {
  return t.endsWith('-cookies');
}

function cookiesPlatform(t: SecretType): CredentialPlatform {
  return t.replace('-cookies', '') as CredentialPlatform;
}

export function AddSecretModal({ onClose, onSaved }: Props) {
  const { data: wallets } = useSWR(['wallets'], () => listWallets());

  const [secretType, setSecretType] = useState<SecretType>('openai-whisper');
  const [label, setLabel] = useState('');
  const [apiKeyValue, setApiKeyValue] = useState('');
  const [cookiesB64, setCookiesB64] = useState('');
  // null = pas encore touché par l'utilisateur → présélection calculée ci-dessous
  const [storageChoice, setStorageChoice] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const walletList = wallets ?? [];
  const effectiveStorage =
    storageChoice ?? (walletList.length > 0 ? walletList[0]!.id : LOCAL_STORAGE_VALUE);

  const cookiesMode = isCookiesType(secretType);
  const value = cookiesMode ? cookiesB64 : apiKeyValue;

  const handleSubmit = async () => {
    if (!label.trim()) {
      setError('Renseigne un libellé');
      return;
    }
    if (!value) {
      setError(cookiesMode ? 'Sélectionne un fichier cookies.txt' : 'Renseigne la valeur du secret');
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await createSecret({
        secret_type: secretType,
        label: label.trim(),
        value,
        wallet_id: effectiveStorage === LOCAL_STORAGE_VALUE ? null : effectiveStorage,
      });
      await onSaved();
    } catch (e) {
      setError(String(e));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div style={{
      position: 'fixed', inset: 0, zIndex: 50,
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      background: 'rgba(0,0,0,0.5)',
    }}>
      <div style={{ width: '100%', maxWidth: 512, background: 'white', padding: 24, borderRadius: 8, boxShadow: '0 4px 12px rgba(0,0,0,0.15)', maxHeight: '90vh', overflowY: 'auto' }}>
        <h2 style={{ marginBottom: 16, fontSize: '1.125rem', fontWeight: 600 }}>Ajouter un secret</h2>

        <label style={{ display: 'block', marginBottom: 12 }}>
          <span style={{ display: 'block', marginBottom: 4, fontSize: 13, fontWeight: 500 }}>Type de secret</span>
          <select
            value={secretType}
            onChange={(e) => setSecretType(e.target.value as SecretType)}
            style={{ width: '100%', padding: '6px 10px', fontSize: 14, border: '1px solid #d1d5db', borderRadius: 4 }}
          >
            {TYPE_OPTIONS.map((t) => (
              <option key={t} value={t}>{SECRET_TYPE_LABELS[t]}</option>
            ))}
          </select>
        </label>

        <label style={{ display: 'block', marginBottom: 12 }}>
          <span style={{ display: 'block', marginBottom: 4, fontSize: 13, fontWeight: 500 }}>Libellé</span>
          <input
            type="text"
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            placeholder="Ex : Clé OpenAI perso"
            style={{ width: '100%', padding: '6px 10px', fontSize: 14, border: '1px solid #d1d5db', borderRadius: 4, boxSizing: 'border-box' }}
          />
        </label>

        {cookiesMode ? (
          <div style={{ marginBottom: 12 }}>
            <span style={{ display: 'block', marginBottom: 4, fontSize: 13, fontWeight: 500 }}>
              Fichier cookies.txt
            </span>
            <CookiesFileInput
              loaded={cookiesB64 !== ''}
              onLoaded={(base64) => {
                setCookiesB64(base64);
                setError(null);
              }}
              onError={setError}
            />
            <CookiesGuide platform={cookiesPlatform(secretType)} />
          </div>
        ) : (
          <label style={{ display: 'block', marginBottom: 12 }}>
            <span style={{ display: 'block', marginBottom: 4, fontSize: 13, fontWeight: 500 }}>Clé API</span>
            <input
              type="password"
              value={apiKeyValue}
              onChange={(e) => setApiKeyValue(e.target.value)}
              placeholder="sk-..."
              style={{ width: '100%', padding: '6px 10px', fontSize: 14, border: '1px solid #d1d5db', borderRadius: 4, boxSizing: 'border-box', fontFamily: 'monospace' }}
            />
          </label>
        )}

        <label style={{ display: 'block', marginBottom: 16 }}>
          <span style={{ display: 'block', marginBottom: 4, fontSize: 13, fontWeight: 500 }}>Stockage</span>
          <select
            value={effectiveStorage}
            onChange={(e) => setStorageChoice(e.target.value)}
            style={{ width: '100%', padding: '6px 10px', fontSize: 14, border: '1px solid #d1d5db', borderRadius: 4 }}
          >
            <option value={LOCAL_STORAGE_VALUE}>Local (base chiffrée)</option>
            {walletList.map((w) => (
              <option key={w.id} value={w.id}>{w.label}</option>
            ))}
          </select>
        </label>

        {error !== null && <p style={{ color: '#dc2626', fontSize: 13, marginBottom: 12 }}>{error}</p>}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button
            type="button"
            onClick={onClose}
            style={{ border: '1px solid #d1d5db', padding: '6px 14px', borderRadius: 4, background: 'white', cursor: 'pointer', fontSize: 13 }}
          >
            Annuler
          </button>
          <button
            type="button"
            onClick={() => void handleSubmit()}
            disabled={submitting || !label.trim() || !value}
            style={{
              background: '#2563eb', color: 'white', padding: '6px 14px', borderRadius: 4, border: 'none',
              cursor: 'pointer', fontSize: 13,
              opacity: submitting || !label.trim() || !value ? 0.5 : 1,
            }}
          >
            {submitting ? 'Ajout…' : 'Ajouter'}
          </button>
        </div>
      </div>
    </div>
  );
}
