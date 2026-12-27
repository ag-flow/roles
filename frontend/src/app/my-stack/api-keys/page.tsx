'use client';

import Link from 'next/link';
import { useState } from 'react';
import type { FormEvent } from 'react';
import useSWR from 'swr';
import { createApiKey, deleteApiKey, listApiKeys } from '@/lib/api/api-keys';
import type { ApiKey, CreatedApiKey } from '@/lib/api/api-keys';
import { describeError } from '@/lib/api/client';
import { ConnectedApps } from './ConnectedApps';
import { formatDate } from './format-date';
import { NewKeyPanel } from './NewKeyPanel';

export default function ApiKeysPage() {
  const { data: keys, error, mutate } = useSWR(['api-keys'], () => listApiKeys());
  const [name, setName] = useState('');
  const [created, setCreated] = useState<CreatedApiKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setFailure(null);
    try {
      await action();
      await mutate();
    } catch (e) {
      setFailure(describeError(e));
    } finally {
      setBusy(false);
    }
  };

  const create = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      setCreated(await createApiKey(name.trim()));
      setName('');
    });
  };

  const remove = (key: ApiKey) => {
    if (!window.confirm(`Supprimer la clé « ${key.name} » ? Les programmes qui l’utilisent seront coupés.`)) return;
    void run(async () => {
      await deleteApiKey(key.id);
      if (created?.id === key.id) setCreated(null);
    });
  };

  return (
    <div>
      <h2 style={{ fontSize: '1.125rem', margin: '0 0 6px' }}>Clés d’API</h2>
      <p style={{ margin: '0 0 16px', fontSize: 14, color: '#4b5563' }}>
        Une clé permet à un programme d’envoyer des travaux en ton nom et d’en lire les résultats. Elle ne donne pas
        accès à tes secrets.{' '}
        <Link href="/my-stack/api-keys/contract" style={{ color: '#2563eb' }}>
          Consulter le contrat de l’API (OpenAPI)
        </Link>
      </p>

      {created && <NewKeyPanel key={created.id} created={created} onClose={() => setCreated(null)} />}

      <form onSubmit={create} style={{ display: 'flex', gap: 8, marginBottom: 16 }}>
        <input
          aria-label="Nom de la clé"
          placeholder="Nom, par exemple : n8n"
          maxLength={60}
          value={name}
          onChange={(e) => setName(e.target.value)}
          style={{ flex: 1, minWidth: 0, padding: '6px 10px', fontSize: 14, border: '1px solid #d1d5db', borderRadius: 4 }}
        />
        <button type="submit" disabled={busy || name.trim() === ''}>Créer la clé</button>
      </form>

      {(failure ?? error) && (
        <p role="alert" style={{ color: '#b91c1c', fontSize: 14 }}>{failure ?? describeError(error)}</p>
      )}
      {keys?.length === 0 && <p style={{ color: '#6b7280', fontSize: 14 }}>Aucune clé.</p>}
      <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
        {keys?.map((key) => (
          <li
            key={key.id}
            style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, padding: '10px 0', borderTop: '1px solid #e5e7eb' }}
          >
            <div>
              <div style={{ fontWeight: 500, fontSize: 14 }}>
                {key.name} <code style={{ color: '#6b7280' }}>{key.prefix}…</code>
              </div>
              <div style={{ fontSize: 12, color: '#6b7280' }}>
                Créée le {formatDate(key.created_at)} ·{' '}
                {key.last_used_at ? `utilisée le ${formatDate(key.last_used_at)}` : 'jamais utilisée'}
              </div>
            </div>
            <button
              type="button"
              disabled={busy}
              aria-label={`Supprimer la clé ${key.name}`}
              onClick={() => remove(key)}
              style={{ padding: '4px 12px', border: '1px solid #fca5a5', borderRadius: 4, background: '#fff', color: '#dc2626', cursor: 'pointer' }}
            >
              Supprimer
            </button>
          </li>
        ))}
      </ul>

      <ConnectedApps />
    </div>
  );
}
