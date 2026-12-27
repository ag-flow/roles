'use client';

import useSWR from 'swr';
import { listWallets } from '@/lib/api/wallets';
import type { Wallet } from '@/lib/api/wallets';

const LOCAL_STORAGE = 'local';

// null = pas encore choisi : le premier coffre, sinon la base chiffrée.
export type StorageChoice = string | null;

export function walletIdFor(choice: StorageChoice, wallets: Wallet[]): string | null {
  const storage = choice ?? wallets[0]?.id ?? LOCAL_STORAGE;
  return storage === LOCAL_STORAGE ? null : storage;
}

// `wallets` reste undefined tant que la liste n'est pas connue, échec compris : rien ne doit
// être enregistré d'ici là, la clé partirait en base au lieu du coffre.
export function useWallets() {
  const { data, error } = useSWR(['wallets'], () => listWallets());
  return { wallets: data, unreadable: data === undefined && error !== undefined };
}

interface Props {
  wallets: Wallet[] | undefined;
  unreadable: boolean;
  choice: StorageChoice;
  onChange: (choice: string) => void;
}

export function StorageField({ wallets, unreadable, choice, onChange }: Props) {
  return (
    <div>
      <label style={{ display: 'block' }}>
        <span style={{ display: 'block', marginBottom: 4, fontSize: 13, fontWeight: 500 }}>Stockage</span>
        <select
          value={wallets === undefined ? '' : walletIdFor(choice, wallets) ?? LOCAL_STORAGE}
          disabled={wallets === undefined}
          onChange={(e) => onChange(e.target.value)}
          style={{ width: '100%', padding: '6px 10px', fontSize: 14, border: '1px solid #d1d5db', borderRadius: 4, boxSizing: 'border-box' }}
        >
          {wallets === undefined ? (
            <option value="">{unreadable ? 'Coffres illisibles' : 'Chargement des coffres…'}</option>
          ) : (
            <option value={LOCAL_STORAGE}>Local (base chiffrée)</option>
          )}
          {(wallets ?? []).map((w) => (
            <option key={w.id} value={w.id}>{w.label}</option>
          ))}
        </select>
      </label>
      {unreadable && (
        <p style={{ margin: '4px 0 0', color: '#dc2626', fontSize: 13 }}>
          Impossible de lire tes coffres : l’ajout attend pour ne pas ranger la clé au mauvais endroit.
          Nouvel essai automatique.
        </p>
      )}
    </div>
  );
}
