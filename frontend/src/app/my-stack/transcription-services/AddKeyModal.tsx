'use client';

import { useState } from 'react';
import useSWR from 'swr';
import { describeError } from '@/lib/api/client';
import { createKey } from '@/lib/api/transcription-keys';
import {
  createSecret,
  deleteSecret,
  listSecrets,
  SECRET_TYPE_LABELS,
  TRANSCRIPTION_SECRET_TYPES,
} from '@/lib/api/secrets';
import { useWallets, walletIdFor } from '@/components/StorageField';
import type { Wallet } from '@/lib/api/wallets';
import { EMPTY_KEY, NewKeyForm } from './NewKeyForm';
import type { NewKey } from './NewKeyForm';
import { RateLimitFields, toDraft, toRateLimit } from '@/components/RateLimitFields';

interface Props {
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}

export function AddKeyModal({ onClose, onSaved }: Props) {
  const { data: secrets, isLoading } = useSWR(['secrets'], () => listSecrets());

  const { wallets, unreadable } = useWallets();

  const [secretId, setSecretId] = useState('');
  const [newKey, setNewKey] = useState<NewKey | null>(null);
  const [label, setLabel] = useState('');
  const [workersCount, setWorkersCount] = useState(1);
  const [rateDraft, setRateDraft] = useState(() => toDraft({ rate_limit_jobs: null, rate_limit_period_s: null }));
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const transcriptionSecrets = (secrets ?? []).filter((s) =>
    TRANSCRIPTION_SECRET_TYPES.some((t) => t === s.secret_type),
  );

  const effectiveSecretId = secretId !== '' ? secretId : transcriptionSecrets[0]?.id ?? '';

  const hasSavedKeys = transcriptionSecrets.length > 0;
  // Rien à choisir dans la liste : la saisie s'ouvre d'elle-même.
  const typedKey = newKey ?? (hasSavedKeys ? null : EMPTY_KEY);
  const typedValue = typedKey?.value.trim() ?? '';
  const hasKey = typedKey !== null ? typedValue !== '' && wallets !== undefined : effectiveSecretId !== '';
  const rateLimit = toRateLimit(rateDraft);
  const ready = hasKey && rateLimit !== null;

  const addKey = (id: string) =>
    createKey({
      secret_id: id,
      label: label.trim() || null,
      workers_count: workersCount,
      ...rateLimit,
    });

  const addTypedKey = async (typed: NewKey, known: Wallet[]) => {
    const secret = await createSecret({
      secret_type: typed.service,
      label: label.trim() || SECRET_TYPE_LABELS[typed.service],
      value: typedValue,
      wallet_id: walletIdFor(typed.storage, known),
    });
    try {
      await addKey(secret.id);
    } catch (e) {
      // Clé refusée : sans ce retrait, chaque essai laisserait un secret inutile.
      await deleteSecret(secret.id);
      throw e;
    }
  };

  const handleSubmit = async () => {
    setSubmitting(true);
    setError(null);
    try {
      if (typedKey === null) await addKey(effectiveSecretId);
      else if (wallets !== undefined) await addTypedKey(typedKey, wallets);
      else return;
      await onSaved();
    } catch (e) {
      setError(describeError(e));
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
      <div style={{ width: '100%', maxWidth: 500, background: 'white', padding: 24, borderRadius: 8, boxShadow: '0 4px 12px rgba(0,0,0,0.15)', maxHeight: '90vh', overflowY: 'auto' }}>
        <h2 style={{ marginBottom: 16, fontSize: '1.125rem', fontWeight: 600 }}>Ajouter une clé de transcription</h2>

        {isLoading ? (
          <p style={{ color: '#6b7280', fontSize: 14 }}>Chargement des secrets…</p>
        ) : (
          <>
            <div style={{ display: 'flex', alignItems: 'flex-end', gap: 8, marginBottom: 12 }}>
              <label style={{ flex: 1, minWidth: 0 }}>
                <span style={{ display: 'block', marginBottom: 4, fontSize: 13, fontWeight: 500 }}>Clé</span>
                <select
                  value={typedKey !== null ? '' : effectiveSecretId}
                  disabled={typedKey !== null}
                  onChange={(e) => setSecretId(e.target.value)}
                  style={{ width: '100%', height: 34, padding: '6px 10px', fontSize: 14, border: '1px solid #d1d5db', borderRadius: 4 }}
                >
                  {typedKey !== null && (
                    <option value="">{hasSavedKeys ? 'Nouvelle clé' : 'Aucune clé enregistrée'}</option>
                  )}
                  {transcriptionSecrets.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.label} ({SECRET_TYPE_LABELS[s.secret_type]})
                    </option>
                  ))}
                </select>
              </label>
              {hasSavedKeys && (
                <button
                  type="button"
                  aria-label={typedKey !== null ? 'Fermer la saisie' : 'Saisir une nouvelle clé'}
                  title={typedKey !== null ? 'Fermer la saisie' : 'Saisir une nouvelle clé'}
                  onClick={() => setNewKey(typedKey !== null ? null : EMPTY_KEY)}
                  style={{ width: 34, height: 34, border: '1px solid #d1d5db', borderRadius: 4, background: 'white', cursor: 'pointer', fontSize: 18, lineHeight: 1 }}
                >
                  {typedKey !== null ? '×' : '+'}
                </button>
              )}
            </div>

            {typedKey !== null && (
              <NewKeyForm
                newKey={typedKey}
                wallets={wallets}
                walletsUnreadable={unreadable}
                onChange={setNewKey}
              />
            )}

            <label style={{ display: 'block', marginBottom: 12 }}>
              <span style={{ display: 'block', marginBottom: 4, fontSize: 13, fontWeight: 500 }}>Libellé (optionnel)</span>
              <input
                type="text"
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                placeholder="Ex: Compte perso"
                style={{ width: '100%', padding: '6px 10px', fontSize: 14, border: '1px solid #d1d5db', borderRadius: 4, boxSizing: 'border-box' }}
              />
            </label>

            <label style={{ display: 'block', marginBottom: 12 }}>
              <span style={{ display: 'block', marginBottom: 4, fontSize: 13, fontWeight: 500 }}>
                Workers (1-5) : {workersCount}
              </span>
              <input
                type="range"
                min={1} max={5} step={1}
                value={workersCount}
                onChange={(e) => setWorkersCount(Number(e.target.value))}
                style={{ width: '100%' }}
              />
            </label>

            <div style={{ marginBottom: 12, fontSize: 13 }}>
              <RateLimitFields draft={rateDraft} onChange={setRateDraft} />
            </div>

            <p style={{ margin: '0 0 16px', fontSize: 13, color: '#6b7280' }}>
              La clé prend la dernière place ; les flèches de la liste changent l’ordre.
            </p>
          </>
        )}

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
            disabled={submitting || !ready}
            style={{
              background: '#2563eb', color: 'white', padding: '6px 14px', borderRadius: 4, border: 'none',
              cursor: 'pointer', fontSize: 13,
              opacity: submitting || !ready ? 0.5 : 1,
            }}
          >
            {submitting ? 'Ajout…' : 'Ajouter'}
          </button>
        </div>
      </div>
    </div>
  );
}
