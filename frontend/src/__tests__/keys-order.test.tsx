import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TranscriptionServicesPage from '@/app/my-stack/transcription-services/page';

const key = (id: string, provider: string) => ({
  id, provider, label: null, status: 'active', priority: 1, workers_count: 1,
  rate_limit_jobs: null, rate_limit_period_s: null, monthly_cap_usd: null,
  current_month_spend_usd: 0, current_balance_usd: null, last_balance_check_at: null,
  last_validated_at: null, created_at: '2026-12-24T10:00:00Z',
});
const KEYS = [key('a', 'assemblyai'), key('d', 'deepgram'), key('s', 'speechmatics')];
const orders: unknown[] = [];

beforeEach(() => {
  orders.length = 0;
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    if (init.method !== 'PUT') return Response.json(KEYS);
    const { key_ids: ids } = JSON.parse(String(init.body)) as { key_ids: string[] };
    orders.push([url, ids]);
    return Response.json(ids.map((id) => KEYS.find((k) => k.id === id)));
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

const shown = () => screen.getAllByText(/^\d\. /).map((node) => node.textContent);

async function open() {
  render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <TranscriptionServicesPage />
    </SWRConfig>,
  );
  await screen.findByText('1. AssemblyAI');
}

describe('ordre des services de transcription', () => {
  it('fait passer un service avant un autre', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Monter Deepgram' }));

    await waitFor(() => expect(shown()).toEqual(['1. Deepgram', '2. AssemblyAI', '3. Speechmatics']));
    expect(orders).toEqual([['/api/transcription-keys/order', ['d', 'a', 's']]]);
  });

  it('descend un service', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Descendre AssemblyAI' }));

    await waitFor(() => expect(shown()[0]).toBe('1. Deepgram'));
  });

  it('ne monte pas le premier et ne descend pas le dernier', async () => {
    await open();

    expect(screen.getByRole('button', { name: 'Monter AssemblyAI' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Descendre Speechmatics' })).toBeDisabled();
  });

  it('signale un service auquel aucune vidéo n’est confiée', async () => {
    await open();

    expect(screen.getAllByText(/Pas encore pris en charge/)).toHaveLength(1);
  });
});
