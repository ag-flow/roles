import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import JobsPage from '@/app/jobs/page';
import type { Job } from '@/lib/api/jobs';

const COUNTS = { total: 1, audio_ready: 0, succeeded: 0, failed: 0 };
const JOB: Job = {
  id: 'j1', url: 'https://www.youtube.com/@chaine', platform: 'youtube', title: null,
  status: 'in_progress', error: null, counts: COUNTS, created_at: '2026-12-24T10:00:00Z',
};
const VIDEO = {
  id: 'v1', url: 'https://youtu.be/v1', title: 'Première', duration_s: 60,
  status: 'in_progress', step: 'audio_ready', error: null,
};
const calls: { method: string; url: string; body: unknown }[] = [];
let jobs: Job[] = [];
let videos: unknown[] = [];
let refusal: unknown = null;
const KEY = { id: 'k1', provider: 'assemblyai', status: 'active', monthly_cap_usd: null, current_month_spend_usd: 0 };
let keys: unknown[] = [];
let segments: { text: string }[] = [];

beforeEach(() => {
  calls.length = 0;
  jobs = [];
  videos = [VIDEO];
  refusal = null;
  keys = [KEY];
  segments = [{ text: 'Bonjour à tous.' }, { text: ' Bienvenue.' }];
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET';
    calls.push({ method, url, body: init.body ? JSON.parse(String(init.body)) : undefined });
    if (method === 'POST') {
      if (refusal) return Response.json({ detail: refusal }, { status: 400 });
      jobs = [JOB, ...jobs];
      return Response.json(JOB, { status: 202 });
    }
    if (url === '/api/transcription-keys') return Response.json(keys);
    if (url === '/api/results/v1') {
      return Response.json({ status: 'succeeded', result: { segments }, expires_at: '2027-01-23T10:00:00Z' });
    }
    if (url === '/api/jobs') return Response.json(jobs);
    return Response.json({ ...jobs.find((j) => url.endsWith(j.id)), videos });
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

function open() {
  render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <JobsPage />
    </SWRConfig>,
  );
}

function send(link: string) {
  fireEvent.change(screen.getByLabelText(/Lien d’une vidéo/), { target: { value: link } });
  fireEvent.click(screen.getByRole('button', { name: 'Envoyer' }));
}

describe('Travaux', () => {
  it('envoie le lien et montre l’avancement de la vidéo', async () => {
    open();
    expect(await screen.findByText(/Aucun travail/)).toBeInTheDocument();
    send('  https://www.youtube.com/@chaine ');

    expect(await screen.findByText('Audio récupéré, en attente de transcription')).toBeInTheDocument();
    expect(calls).toContainEqual({
      method: 'POST', url: '/api/jobs', body: { url: 'https://www.youtube.com/@chaine' },
    });
    expect(screen.getByLabelText(/Lien d’une vidéo/)).toHaveValue('');
  });

  it('garde le lien refusé et explique pourquoi', async () => {
    refusal = { code: 'UNSUPPORTED_PLATFORM', message: 'unsupported host', details: {} };
    open();
    send('https://example.org/v');

    expect(await screen.findByRole('alert')).toHaveTextContent('ni YouTube, ni Instagram, ni TikTok');
    expect(screen.getByLabelText(/Lien d’une vidéo/)).toHaveValue('https://example.org/v');
  });

  it('résume une chaîne et donne la raison de chaque échec', async () => {
    jobs = [{
      ...JOB, status: 'completed_with_failures',
      counts: { total: 3, audio_ready: 0, succeeded: 2, failed: 1 },
    }];
    videos = [{ ...VIDEO, status: 'failed', step: null, error: 'vidéo privée' }];
    open();

    expect(await screen.findByText('Terminé avec des échecs')).toBeInTheDocument();
    expect(screen.getByText(/3 vidéos · 2 transcrites · 1 échec/)).toBeInTheDocument();
    expect(await screen.findByText('vidéo privée')).toBeInTheDocument();
  });

  it('n’ouvre que le travail le plus récent, les autres au clic', async () => {
    jobs = [JOB, { ...JOB, id: 'j2', title: 'Ancienne' }];
    open();
    await screen.findByText('Audio récupéré, en attente de transcription');
    expect(calls.some((c) => c.url === '/api/jobs/j2')).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: /Ancienne/ }));

    await waitFor(() => expect(calls.some((c) => c.url === '/api/jobs/j2')).toBe(true));
  });

  it('annonce la recherche des vidéos tant qu’aucune n’est connue', async () => {
    jobs = [{ ...JOB, counts: { ...COUNTS, total: 0 } }];
    videos = [];
    open();

    expect(await screen.findByText(/Recherche des vidéos/)).toBeInTheDocument();
  });

  it('affiche le texte d’une vidéo transcrite, à la demande', async () => {
    jobs = [{ ...JOB, status: 'succeeded' }];
    videos = [{ ...VIDEO, status: 'succeeded', step: null }];
    open();
    const read = await screen.findByRole('button', { name: 'Lire le texte' });
    expect(calls.some((c) => c.url === '/api/results/v1')).toBe(false);

    fireEvent.click(read);

    expect(await screen.findByText('Bonjour à tous. Bienvenue.')).toBeInTheDocument();
    expect(screen.getByText(/Disponible jusqu’au 23\/01\/2027/)).toBeInTheDocument();
  });

  it('dit qu’une vidéo transcrite ne contient aucune parole', async () => {
    jobs = [{ ...JOB, status: 'succeeded' }];
    videos = [{ ...VIDEO, status: 'succeeded', step: null }];
    segments = [];
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Lire le texte' }));

    expect(await screen.findByText('Aucune parole détectée.')).toBeInTheDocument();
  });

  it.each([
    [[], /Aucune clé AssemblyAI enregistrée/],
    [[{ ...KEY, provider: 'deepgram' }], /Aucune clé AssemblyAI enregistrée/],
    [[{ ...KEY, status: 'invalid' }], /clé AssemblyAI est refusée/],
    [[{ ...KEY, status: 'exhausted' }], /plus de crédit/],
    [[{ ...KEY, monthly_cap_usd: 5, current_month_spend_usd: 5 }], /plafond mensuel/],
  ])('prévient qu’aucune clé ne peut servir (%#)', async (saved, message) => {
    keys = saved;
    open();

    expect(await screen.findByRole('status')).toHaveTextContent(message);
    expect(screen.getByRole('link', { name: 'Gérer les clés' })).toHaveAttribute('href', '/my-stack/transcription-services');
  });

  it('ne prévient de rien quand une clé est utilisable', async () => {
    keys = [{ ...KEY, status: 'invalid' }, { ...KEY, id: 'k2' }];
    open();
    await screen.findByText(/Aucun travail/);
    await waitFor(() => expect(calls.some((c) => c.url === '/api/transcription-keys')).toBe(true));

    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});
