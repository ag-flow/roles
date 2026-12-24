'use client';

import { useState, useSyncExternalStore } from 'react';
import useSWR from 'swr';
import { CopyField } from '@/components/CopyField';
import { describeError } from '@/lib/api/client';
import { listConnectedApps, revokeConnectedApp } from '@/lib/api/oauth';
import type { ConnectedApp } from '@/lib/api/oauth';
import { formatDate } from './format-date';

const never = () => () => undefined;

/** Applications connectées sans clé, par la page « Autoriser ». */
export function ConnectedApps() {
  const { data: apps, error, mutate } = useSWR(['connected-apps'], () => listConnectedApps());
  // Vide au rendu serveur, qui ne connaît pas l'adresse vue par le navigateur.
  const origin = useSyncExternalStore(never, () => window.location.origin, () => '');
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  const revoke = async (app: ConnectedApp) => {
    if (!window.confirm(`Retirer l’accès de ${app.client_name} ? Il sera coupé aussitôt.`)) return;
    setBusy(true);
    setFailure(null);
    try {
      await revokeConnectedApp(app.id);
      await mutate();
    } catch (e) {
      setFailure(describeError(e));
    } finally {
      setBusy(false);
    }
  };

  const problem = failure ?? (error ? describeError(error) : null);
  return (
    <section style={{ marginTop: 32 }}>
      <h2 style={{ fontSize: '1.125rem', margin: '0 0 6px' }}>Applications autorisées</h2>
      <p style={{ margin: 0, fontSize: 14, color: '#4b5563' }}>
        Claude peut se connecter sans clé : ajoute-lui un connecteur personnalisé avec cette adresse.
      </p>
      <CopyField label="Adresse du MCP" value={`${origin}/mcp`} />
      {problem && <p role="alert" style={{ color: '#b91c1c', fontSize: 14 }}>{problem}</p>}
      {apps?.length === 0 && <p style={{ color: '#6b7280', fontSize: 14 }}>Aucune application.</p>}
      <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
        {apps?.map((app) => (
          <li
            key={app.id}
            style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, padding: '10px 0', borderTop: '1px solid #e5e7eb' }}
          >
            <div>
              <div style={{ fontWeight: 500, fontSize: 14 }}>{app.client_name}</div>
              <div style={{ fontSize: 12, color: '#6b7280' }}>
                Autorisée le {formatDate(app.created_at)} ·{' '}
                {app.last_used_at ? `utilisée le ${formatDate(app.last_used_at)}` : 'jamais utilisée'}
              </div>
            </div>
            <button
              type="button"
              disabled={busy}
              aria-label={`Retirer l’accès de ${app.client_name}`}
              onClick={() => void revoke(app)}
              style={{ padding: '4px 12px', border: '1px solid #fca5a5', borderRadius: 4, background: '#fff', color: '#dc2626', cursor: 'pointer' }}
            >
              Retirer
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
