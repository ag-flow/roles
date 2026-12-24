'use client';

import { CopyField } from '@/components/CopyField';
import type { CreatedApiKey } from '@/lib/api/api-keys';

/** Montre la clé tout juste créée : elle ne pourra plus être relue. */
export function NewKeyPanel({ created, onClose }: { created: CreatedApiKey; onClose: () => void }) {
  const example = [
    `curl -X POST ${window.location.origin}/api/jobs`,
    `  -H "Authorization: Bearer ${created.key}"`,
    '  -H "Content-Type: application/json"',
    `  -d '{"url": "https://www.youtube.com/watch?v=…"}'`,
  ].join(' \\\n');

  return (
    <section style={{ border: '1px solid #86efac', background: '#f0fdf4', borderRadius: 6, padding: 14, marginBottom: 16, fontSize: 14 }}>
      <strong>Copie la clé « {created.name} » maintenant : elle ne sera plus affichée.</strong>
      <CopyField label="Nouvelle clé d’API" value={created.key} />
      <div style={{ fontSize: 13 }}>Exemple, pour envoyer un lien :</div>
      <pre style={{ background: '#fff', border: '1px solid #e5e7eb', padding: 10, overflowX: 'auto', fontSize: 12 }}>{example}</pre>
      <button type="button" onClick={onClose}>J’ai copié la clé</button>
    </section>
  );
}
