'use client';

import { useState } from 'react';
import type { CreatedApiKey } from '@/lib/api/api-keys';

/** Montre la clé tout juste créée : elle ne pourra plus être relue. */
export function NewKeyPanel({ created, onClose }: { created: CreatedApiKey; onClose: () => void }) {
  const [copied, setCopied] = useState<boolean | null>(null);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(created.key);
      setCopied(true);
    } catch {
      // Presse-papiers refusé hors HTTPS : la clé reste sélectionnable à la main.
      setCopied(false);
    }
  };

  const example = [
    `curl -X POST ${window.location.origin}/api/jobs`,
    `  -H "Authorization: Bearer ${created.key}"`,
    '  -H "Content-Type: application/json"',
    `  -d '{"url": "https://www.youtube.com/watch?v=…"}'`,
  ].join(' \\\n');

  return (
    <section style={{ border: '1px solid #86efac', background: '#f0fdf4', borderRadius: 6, padding: 14, marginBottom: 16, fontSize: 14 }}>
      <strong>Copie la clé « {created.name} » maintenant : elle ne sera plus affichée.</strong>
      <div style={{ display: 'flex', gap: 8, margin: '10px 0' }}>
        <input
          readOnly
          aria-label="Nouvelle clé d’API"
          value={created.key}
          onFocus={(e) => e.target.select()}
          style={{ flex: 1, minWidth: 0, padding: '6px 10px', fontFamily: 'monospace', border: '1px solid #d1d5db', borderRadius: 4 }}
        />
        <button type="button" onClick={() => void copy()}>{copied ? 'Copiée' : 'Copier'}</button>
      </div>
      {copied === false && <p style={{ margin: '0 0 10px' }}>Copie impossible : sélectionne la clé à la main.</p>}
      <div style={{ fontSize: 13 }}>Exemple, pour envoyer un lien :</div>
      <pre style={{ background: '#fff', border: '1px solid #e5e7eb', padding: 10, overflowX: 'auto', fontSize: 12 }}>{example}</pre>
      <button type="button" onClick={onClose}>J’ai copié la clé</button>
    </section>
  );
}
