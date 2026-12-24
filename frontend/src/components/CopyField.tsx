'use client';

import { useState } from 'react';

/** Valeur à copier d'un clic, ou à la main si le presse-papiers est refusé (site sans HTTPS). */
export function CopyField({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState<boolean | null>(null);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <>
      <div style={{ display: 'flex', gap: 8, margin: '10px 0' }}>
        <input
          readOnly
          aria-label={label}
          value={value}
          onFocus={(e) => e.target.select()}
          style={{ flex: 1, minWidth: 0, padding: '6px 10px', fontFamily: 'monospace', border: '1px solid #d1d5db', borderRadius: 4 }}
        />
        <button type="button" onClick={() => void copy()}>{copied ? 'Copié' : 'Copier'}</button>
      </div>
      {copied === false && <p style={{ margin: '0 0 10px', fontSize: 14 }}>Copie impossible : sélectionne le texte à la main.</p>}
    </>
  );
}
