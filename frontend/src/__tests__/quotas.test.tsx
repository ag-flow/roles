import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import QuotasPage from '@/app/my-stack/quotas/page';

const KEY = { id: 'k1', provider: 'assemblyai', label: 'Bureau', status: 'active', monthly_cap_usd: null, current_month_spend_usd: 0.04 };
const posts: string[] = [];
let keys: (typeof KEY)[] = [];
let failing = false;

beforeEach(() => {
  posts.length = 0;
  failing = false;
  keys = [KEY, { ...KEY, id: 'k2', provider: 'deepgram', label: 'Autre', current_month_spend_usd: 0 }];
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    if (init.method === 'POST') {
      posts.push(url);
      if (failing) return Response.json({ detail: 'key not found' }, { status: 404 });
      keys = keys.map((k) => (url.includes(k.id) ? { ...k, current_month_spend_usd: 0 } : k));
      return Response.json({});
    }
    return Response.json(keys);
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

async function openCard(name: string) {
  render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <QuotasPage />
    </SWRConfig>,
  );
  return within(await screen.findByRole('group', { name }));
}

describe('Quotas', () => {
  it('remet à zéro la dépense d’une clé, après confirmation', async () => {
    const card = await openCard('AssemblyAI');
    fireEvent.click(card.getByRole('button', { name: 'Remettre à zéro' }));
    expect(posts).toEqual([]);

    fireEvent.click(card.getByRole('button', { name: 'Confirmer la remise à zéro' }));

    expect(await card.findByText('$0.00')).toBeInTheDocument();
    expect(posts).toEqual(['/api/transcription-keys/k1/reset-spend']);
    await waitFor(() => expect(card.getByRole('button', { name: 'Remettre à zéro' })).toBeDisabled());
  });

  it('n’a rien à remettre à zéro sur une clé sans dépense', async () => {
    const card = await openCard('Deepgram');

    expect(card.getByRole('button', { name: 'Remettre à zéro' })).toBeDisabled();
  });

  it('dit que la remise à zéro a échoué', async () => {
    failing = true;
    const card = await openCard('AssemblyAI');
    fireEvent.click(card.getByRole('button', { name: 'Remettre à zéro' }));
    fireEvent.click(card.getByRole('button', { name: 'Confirmer la remise à zéro' }));

    expect(await card.findByRole('alert')).toBeInTheDocument();
    expect(card.getByText('$0.04')).toBeInTheDocument();
  });
});
