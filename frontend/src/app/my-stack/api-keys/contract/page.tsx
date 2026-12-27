'use client';

import Link from 'next/link';
import useSWR from 'swr';
import { describeError } from '@/lib/api/client';
import { getContract } from '@/lib/api/contract';
import type { Contract } from '@/lib/api/contract';
import { ContractViewer } from './ContractViewer';

function download(contract: Contract) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(contract, null, 2)], { type: 'application/json' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `roles-${contract.info.version}.openapi.json`;
  link.click();
  URL.revokeObjectURL(url);
}

export default function ContractPage() {
  // Sans relecture au retour sur l'onglet : elle replierait tout ce qui a été ouvert.
  const { data: contract, error } = useSWR(['contract'], () => getContract(), { revalidateOnFocus: false });

  return (
    <div>
      <Link href="/my-stack/api-keys" style={{ fontSize: 14, color: '#6b7280', textDecoration: 'none' }}>
        ← Clés d’API
      </Link>
      <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 12, margin: '8px 0 6px' }}>
        <h2 style={{ fontSize: '1.125rem', margin: 0 }}>Contrat de l’API</h2>
        {contract && (
          <button type="button" onClick={() => download(contract)}>
            Télécharger (OpenAPI, JSON)
          </button>
        )}
      </div>
      <p style={{ margin: 0, fontSize: 14, color: '#4b5563' }}>
        Ce qu’un programme peut appeler, en REST ou par le MCP. Les outils MCP sont décrits dans « Schemas », en bas de page.
      </p>
      {error && <p role="alert" style={{ color: '#b91c1c', fontSize: 14 }}>{describeError(error)}</p>}
      {!contract && !error && <p style={{ color: '#6b7280', fontSize: 14 }}>Chargement…</p>}
      {contract && <ContractViewer contract={contract} />}
    </div>
  );
}
