'use client';

import Link from 'next/link';
import useSWR from 'swr';
import { PLATFORM_LABELS, accountName, oldestFirst } from '@/lib/account-names';
import { listCredentials } from '@/lib/api/credentials';
import type { UserCredential } from '@/lib/types';

function explain({ status, paused_until }: UserCredential): string | null {
  if (status !== 'active') return 'connexion refusée, il ne sert plus.';
  if (!paused_until) return null;
  const until = new Date(paused_until).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' });
  return `mis de côté jusqu’au ${until}, après 3 échecs de suite.`;
}

export function BlockedAccounts() {
  // Relus régulièrement : un compte peut être mis de côté ou resservir en cours de route.
  const { data } = useSWR(['credentials'], () => listCredentials(), { refreshInterval: 15000 });
  const blocked = oldestFirst(data ?? []).filter(explain);
  if (blocked.length === 0) return null;

  return (
    <div role="status" style={{ margin: '0 0 16px', padding: '10px 14px', background: '#fee2e2', border: '1px solid #fecaca', borderRadius: 4, fontSize: 14 }}>
      <ul aria-label="Comptes bloqués" style={{ margin: 0, padding: 0, listStyle: 'none', overflowWrap: 'anywhere' }}>
        {blocked.map((account) => (
          <li key={account.id}>
            {`${PLATFORM_LABELS[account.platform]} · ${accountName(account)} : ${explain(account)}`}
          </li>
        ))}
      </ul>
      <Link href="/my-stack/social-accounts">Gérer les comptes</Link>
    </div>
  );
}
