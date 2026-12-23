'use client';

import { useState } from 'react';
import { ApiError } from '@/lib/api/client';
import { createCredential } from '@/lib/api/credentials';
import { createSecret, deleteSecret, SECRET_TYPE_LABELS } from '@/lib/api/secrets';
import type { SecretType } from '@/lib/api/secrets';
import type { CredentialPlatform } from '@/lib/types';
import { CookiesFileInput } from './CookiesFileInput';
import { CookiesGuide } from './CookiesGuide';

interface Props {
  platform: CredentialPlatform;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}

const LABELS: Record<CredentialPlatform, string> = {
  youtube: 'YouTube',
  instagram: 'Instagram',
  tiktok: 'TikTok',
};

function describeError(e: unknown): string {
  if (!(e instanceof ApiError)) return String(e);
  try {
    return `Refusé : ${(JSON.parse(e.body) as { detail: string }).detail}`;
  } catch {
    return `Refusé (${e.status})`;
  }
}

export function AddAccountModal({ platform, onClose, onSaved }: Props) {
  const [label, setLabel] = useState('');
  const [cookiesB64, setCookiesB64] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const createAccount = async () => {
    const cookiesType = `${platform}-cookies` as SecretType;
    const name = label.trim();
    const secret = await createSecret({
      secret_type: cookiesType,
      label: name !== '' ? name : SECRET_TYPE_LABELS[cookiesType],
      value: cookiesB64,
    });
    try {
      await createCredential({ secret_id: secret.id, label: name !== '' ? name : null });
    } catch (e) {
      // Cookies refusés : sans ce retrait, chaque essai laisserait un secret inutile.
      await deleteSecret(secret.id);
      throw e;
    }
  };

  const handleSubmit = async () => {
    setSubmitting(true);
    setError(null);
    try {
      await createAccount();
      await onSaved();
    } catch (e) {
      setError(describeError(e));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 50,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        backgroundColor: 'rgba(0,0,0,0.5)',
      }}
    >
      <div
        style={{
          width: '100%',
          maxWidth: 512,
          borderRadius: 8,
          backgroundColor: '#fff',
          padding: '1.5rem',
          boxShadow: '0 20px 60px rgba(0,0,0,0.2)',
        }}
      >
        <h2 style={{ margin: '0 0 1rem', fontSize: '1.125rem', fontWeight: 600 }}>
          Ajouter un compte {LABELS[platform]}
        </h2>
        <p style={{ margin: '0 0 1rem', fontSize: '0.875rem', color: '#4b5563' }}>
          Facultatif : un compte ne sert qu&apos;aux vidéos qui demandent d&apos;être connecté.
        </p>

        <label style={{ display: 'block', marginBottom: 12 }}>
          <span
            style={{ display: 'block', marginBottom: 4, fontSize: '0.875rem', fontWeight: 500 }}
          >
            Libellé (optionnel)
          </span>
          <input
            type="text"
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            placeholder="Ex : Compte perso"
            style={{
              width: '100%',
              boxSizing: 'border-box',
              border: '1px solid #d1d5db',
              borderRadius: 4,
              padding: '0.5rem 0.75rem',
              fontSize: '0.875rem',
            }}
          />
        </label>

        <CookiesFileInput
          loaded={cookiesB64 !== ''}
          onLoaded={(base64) => {
            setCookiesB64(base64);
            setError(null);
          }}
          onError={setError}
        />
        <CookiesGuide platform={platform} />

        {error !== null && (
          <p style={{ marginTop: 12, fontSize: '0.875rem', color: '#dc2626' }}>{error}</p>
        )}

        <div style={{ marginTop: 16, display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button
            type="button"
            onClick={onClose}
            style={{
              padding: '0.5rem 1rem',
              fontSize: '0.875rem',
              border: '1px solid #d1d5db',
              borderRadius: 4,
              background: '#fff',
              cursor: 'pointer',
            }}
          >
            Annuler
          </button>
          <button
            type="button"
            onClick={() => void handleSubmit()}
            disabled={submitting || cookiesB64 === ''}
            style={{
              padding: '0.5rem 1rem',
              fontSize: '0.875rem',
              borderRadius: 4,
              border: 'none',
              backgroundColor: submitting || cookiesB64 === '' ? '#93c5fd' : '#2563eb',
              color: '#fff',
              cursor: submitting || cookiesB64 === '' ? 'not-allowed' : 'pointer',
            }}
          >
            {submitting ? 'Ajout…' : 'Ajouter'}
          </button>
        </div>
      </div>
    </div>
  );
}
