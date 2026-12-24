'use client';

import { useEffect, useState } from 'react';

function describeWait(ms: number): string {
  const total = Math.ceil(ms / 1000);
  if (total <= 0) return 'imminent';
  const minutes = Math.floor(total / 60);
  const pad = (n: number) => String(n).padStart(2, '0');
  if (minutes >= 60) return `dans ${Math.floor(minutes / 60)} h ${pad(minutes % 60)} min`;
  return minutes > 0 ? `dans ${minutes} min ${pad(total % 60)} s` : `dans ${total} s`;
}

export function NextDownload({ at }: { at: string }) {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  return (
    <span role="timer" style={{ color: '#1d4ed8', fontVariantNumeric: 'tabular-nums' }}>
      Prochain téléchargement {describeWait(Date.parse(at) - now)}
    </span>
  );
}
