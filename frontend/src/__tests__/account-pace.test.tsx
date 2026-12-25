import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import SocialAccountsPage from '@/app/my-stack/social-accounts/page';

const ACCOUNT = {
  id: 'c1', platform: 'instagram', label: 'Compte secondaire', status: 'active', last_validated_at: null,
  expires_at: null, paused_until: null as string | null, calls_count: 0, failed_count: 0, number: 1, created_at: '2026-12-24T10:00:00Z', rate_limit_jobs: null, rate_limit_period_s: null,
};
const patches: { url: string; body: unknown }[] = [];
let accounts: unknown[] = [];

beforeEach(() => {
  patches.length = 0;
  accounts = [ACCOUNT];
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    if (init.method === 'PATCH') {
      const body = JSON.parse(String(init.body)) as object;
      patches.push({ url, body });
      accounts = [{ ...ACCOUNT, ...body }];
      return Response.json(accounts[0]);
    }
    return Response.json(accounts);
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Rythme d’un compte', () => {
  it('limite les appels d’un compte par minute', async () => {
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <SocialAccountsPage />
      </SWRConfig>,
    );
    fireEvent.click(await screen.findByLabelText('Limiter le rythme'));
    fireEvent.change(screen.getByLabelText('Nombre d’appels'), { target: { value: '10' } });
    fireEvent.change(screen.getByLabelText('Durée de la période'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer le rythme' }));

    await waitFor(() => expect(screen.queryByRole('button', { name: 'Enregistrer le rythme' })).not.toBeInTheDocument());
    expect(patches).toEqual([{ url: '/api/credentials/c1', body: { rate_limit_jobs: 10, rate_limit_period_s: 60 } }]);
    expect(screen.getByLabelText('Nombre d’appels')).toHaveValue(10);
  });

  it('compte les erreurs d’un compte', async () => {
    accounts = [
      { ...ACCOUNT, calls_count: 57, failed_count: 3 },
      { ...ACCOUNT, id: 'c2', calls_count: 1 },
      { ...ACCOUNT, id: 'c3' },
    ];
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <SocialAccountsPage />
      </SWRConfig>,
    );

    expect(await screen.findByText('Erreurs : 3 sur 57 appels')).toBeInTheDocument();
    expect(screen.getByText('Erreurs : 0 sur 1 appel')).toBeInTheDocument();
    expect(screen.getByText('Aucun appel')).toBeInTheDocument();
  });

  it('signale un compte mis de côté', async () => {
    accounts = [ACCOUNT, { ...ACCOUNT, id: 'c2', paused_until: '2026-12-24T15:26:00Z' }];
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <SocialAccountsPage />
      </SWRConfig>,
    );

    expect(await screen.findAllByText(/Mis de côté jusqu’au/)).toHaveLength(1);
  });

  it('nomme par leur numéro les comptes sans libellé, dans leur ordre d’ajout', async () => {
    const day = (d: number) => `2026-12-${d}T10:00:00Z`;
    accounts = [
      { ...ACCOUNT, id: 'i4', label: null, number: 4, created_at: day(24) },
      { ...ACCOUNT, id: 'y1', label: null, platform: 'youtube', created_at: day(23) },
      { ...ACCOUNT, id: 'i2', label: 'Compte perso', number: 2, created_at: day(22) },
      { ...ACCOUNT, id: 'i1', label: ' ', created_at: day(21) },
    ];
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <SocialAccountsPage />
      </SWRConfig>,
    );

    await screen.findByText('Compte perso');
    const names = screen.getAllByText(/^Compte (perso|\d+)$/).map((e) => e.textContent);
    expect(names).toEqual(['Compte 1', 'Compte 1', 'Compte perso', 'Compte 4']);
  });
});
