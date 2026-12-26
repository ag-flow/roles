import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NextDownload } from '@/app/jobs/NextDownload';
import { platformLabel } from '@/app/jobs/labels';
import JobsPage from '@/app/jobs/page';
import type { Job } from '@/lib/api/jobs';

const COUNTS = { total: 1, audio_ready: 0, succeeded: 0, failed: 0, duplicates: 0 };
const JOB: Job = {
  id: 'j1', url: 'https://www.youtube.com/@chaine', platform: 'youtube', title: null,
  status: 'in_progress', error: null, counts: COUNTS, created_at: '2026-12-24T10:00:00Z',
  rate_limit_jobs: 1, rate_limit_period_s: 300, searching: false, next_download_at: null,
  waiting_for_previous: false,
};
const VIDEO = {
  id: 'v1', url: 'https://youtu.be/v1', title: 'Première', duration_s: 60,
  status: 'in_progress', step: 'audio_ready', error: null, transcribed_by: null, account_id: null as string | null, is_next: false,
  original: null,
};
const calls: { method: string; url: string; body: unknown }[] = [];
let jobs: Job[] = [];
let videos: unknown[] = [];
let refusal: unknown = null;
const KEY = { id: 'k1', provider: 'assemblyai', status: 'active', monthly_cap_usd: null, current_month_spend_usd: 0 };
let keys: unknown[] = [];
let accounts: unknown[] = [];
let segments: { text: string }[] = [];

beforeEach(() => {
  calls.length = 0;
  jobs = [];
  videos = [VIDEO];
  refusal = null;
  keys = [KEY];
  accounts = [];
  segments = [{ text: 'Bonjour à tous.' }, { text: ' Bienvenue.' }];
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET';
    calls.push({ method, url, body: init.body ? JSON.parse(String(init.body)) : undefined });
    if (method === 'DELETE') {
      if (refusal) return Response.json({ detail: refusal }, { status: 409 });
      if (url.endsWith('/gone')) return Response.json({ detail: { code: 'UNKNOWN_JOB' } }, { status: 404 });
      if (url.endsWith('/busy')) return Response.json({ detail: { code: 'JOB_BUSY' } }, { status: 409 });
      jobs = jobs.filter((j) => !url.endsWith(j.id));
      return new Response(null, { status: 204 });
    }
    if (method === 'PATCH') {
      const pace = JSON.parse(String(init.body)) as Partial<Job>;
      jobs = jobs.map((j) => (url.endsWith(j.id) ? { ...j, ...pace } : j));
      return Response.json({});
    }
    if (method === 'POST') {
      if (refusal) return Response.json({ detail: refusal }, { status: 400 });
      if (url.endsWith('/cancel')) {
        jobs = jobs.map((j) => (url.includes(j.id) ? { ...j, status: 'failed', error: 'CANCELLED' } : j));
        return Response.json({});
      }
      if (url.endsWith('/retry') || url.endsWith('/resume')) {
        jobs = jobs.map((j) => (url.includes(j.id) ? { ...j, status: 'in_progress', error: null } : j));
        return Response.json({}, { status: 202 });
      }
      jobs = [JOB, ...jobs];
      return Response.json(JOB, { status: 202 });
    }
    if (url === '/api/credentials') return Response.json(accounts);
    if (url === '/api/transcription-keys') return Response.json(keys);
    if (url === '/api/results/v1') {
      return Response.json({ status: 'succeeded', result: { segments, model: 'universal-3-pro' }, expires_at: '2027-01-23T10:00:00Z' });
    }
    if (url === '/api/jobs') return Response.json(jobs);
    return Response.json({ ...jobs.find((j) => url.endsWith(j.id)), videos });
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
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

  it('annonce qu’un fichier vidéo peut être envoyé par son lien direct', () => {
    open();
    const field = screen.getByLabelText(/Lien d’une vidéo ou d’une chaîne \(YouTube, Instagram, TikTok\)/);
    expect(field).toBe(screen.getByLabelText(/lien direct d’un fichier vidéo \(MP4, MPEG…\)/));
  });

  it('nomme la plateforme d’un fichier, jamais « web »', () => {
    expect(platformLabel('web')).toBe('Fichier vidéo');
    expect(platformLabel('tiktok')).toBe('TikTok');
  });

  it('montre la raison d’un fichier en échec et le relance', async () => {
    const url = 'https://exemple.fr/visuel/presentation.mp4';
    jobs = [{
      ...JOB, url, platform: 'web', title: 'presentation.mp4', status: 'failed',
      error: 'fichier introuvable à cette adresse', counts: { ...COUNTS, failed: 1 },
    }];
    videos = [{ ...VIDEO, url, title: 'presentation.mp4', status: 'failed', step: null, error: 'fichier introuvable à cette adresse' }];
    open();

    expect((await screen.findAllByText(/fichier introuvable à cette adresse/)).length).toBeGreaterThan(0);
    expect(screen.queryByText(/\bweb\b/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Relancer' }));
    await waitFor(() => expect(calls).toContainEqual({ method: 'POST', url: '/api/jobs/j1/retry', body: undefined }));
  });

  it('garde le lien refusé et explique pourquoi', async () => {
    refusal = { code: 'UNSUPPORTED_PLATFORM', message: 'unsupported host', details: {} };
    open();
    send('https://example.org/v');

    expect(await screen.findByRole('alert')).toHaveTextContent('ni YouTube, ni Instagram, ni TikTok, ni celui d’un fichier vidéo');
    expect(screen.getByRole('alert')).toHaveTextContent('l’adresse du fichier, pas celle de la page');
    expect(screen.getByLabelText(/Lien d’une vidéo/)).toHaveValue('https://example.org/v');
  });

  it('résume une chaîne et donne la raison de chaque échec', async () => {
    jobs = [{
      ...JOB, status: 'completed_with_failures',
      counts: { total: 3, audio_ready: 0, succeeded: 2, failed: 1, duplicates: 0 },
    }];
    videos = [{ ...VIDEO, status: 'failed', step: null, error: 'vidéo privée' }];
    open();

    expect(await screen.findByText('Terminé avec des échecs')).toBeInTheDocument();
    expect(screen.getByText(/3 vidéos · 2 transcrites · 1 échec/)).toBeInTheDocument();
    expect(await screen.findByText('vidéo privée')).toBeInTheDocument();
  });

  it('replie un travail sur ses commandes et une barre d’avancement', async () => {
    jobs = [{ ...JOB, counts: { total: 255, audio_ready: 0, succeeded: 23, failed: 3, duplicates: 0 } }];
    open();
    expect(await screen.findByText('Première')).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    const toggle = screen.getByRole('button', { name: /@chaine/ });

    fireEvent.click(toggle);

    expect(screen.queryByText('Première')).not.toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: 'Avancement' })).toHaveAttribute('aria-valuenow', '10');
    expect(screen.getByRole('button', { name: 'Mettre en pause' })).toBeInTheDocument();

    fireEvent.click(toggle);
    expect(await screen.findByText('Première')).toBeInTheDocument();
  });

  it('ne montre pas de barre tant que la recherche dure', async () => {
    jobs = [{ ...JOB, searching: true, counts: { ...COUNTS, total: 24 } }];
    open();
    fireEvent.click(await screen.findByRole('button', { name: /@chaine/ }));

    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });

  it('n’ouvre que le travail le plus récent, les autres au clic', async () => {
    jobs = [JOB, { ...JOB, id: 'j2', title: 'Ancienne' }];
    open();
    await screen.findByText('Audio récupéré, en attente de transcription');
    expect(calls.some((c) => c.url === '/api/jobs/j2')).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: /Ancienne/ }));

    await waitFor(() => expect(calls.some((c) => c.url === '/api/jobs/j2')).toBe(true));
  });

  it('relance un travail replié dont le lien a été refusé', async () => {
    const refused: Job = { ...JOB, status: 'failed', error: 'connexion requise', counts: { ...COUNTS, total: 0 } };
    jobs = [{ ...JOB, id: 'j0', title: 'Récent' }, refused];
    videos = [];
    open();

    expect(await screen.findByRole('button', { name: /chaine/ })).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(screen.getByRole('button', { name: 'Relancer' }));

    expect(await screen.findByText(/Recherche des vidéos/)).toBeInTheDocument();
    expect(calls).toContainEqual({ method: 'POST', url: '/api/jobs/j1/retry', body: undefined });
    expect(screen.queryByRole('button', { name: 'Relancer' })).not.toBeInTheDocument();
  });

  it('relance seulement les vidéos en échec d’une chaîne', async () => {
    jobs = [{ ...JOB, status: 'completed_with_failures', counts: { ...COUNTS, total: 3, succeeded: 1, failed: 2 } }];
    open();

    expect(await screen.findByRole('button', { name: 'Relancer les 2 vidéos en échec' })).toBeInTheDocument();
  });

  it.each([
    ['succeeded', null],
    ['in_progress', null],
    ['failed', 'CANCELLED'],
  ] as const)('ne propose pas de relancer un travail %s (%s)', async (status, error) => {
    jobs = [{ ...JOB, status, error }];
    open();
    await screen.findByRole('link', { name: 'Ouvrir le lien' });

    expect(screen.queryByRole('button', { name: /Relancer/ })).not.toBeInTheDocument();
  });

  it('montre le rythme d’une chaîne et permet de le changer', async () => {
    jobs = [{ ...JOB, counts: { ...COUNTS, total: 40 } }];
    open();
    const every = await screen.findByLabelText('Durée de la période');
    expect(screen.getByLabelText('Nombre de vidéos')).toHaveValue(1);
    expect(every).toHaveValue(5);

    fireEvent.change(every, { target: { value: '10' } });
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer le rythme' }));

    await waitFor(() => expect(screen.queryByRole('button', { name: 'Enregistrer le rythme' })).not.toBeInTheDocument());
    expect(calls).toContainEqual({
      method: 'PATCH', url: '/api/jobs/j1', body: { rate_limit_jobs: 1, rate_limit_period_s: 600 },
    });
    expect(screen.getByLabelText('Durée de la période')).toHaveValue(10);
  });

  it.each([
    ['une seule vidéo', { counts: COUNTS }],
    ['une chaîne terminée', { status: 'succeeded', counts: { ...COUNTS, total: 3, succeeded: 3 } }],
    ['une chaîne en pause', { status: 'failed', error: 'CANCELLED', counts: { ...COUNTS, total: 3 } }],
  ] as [string, Partial<Job>][])('ne propose pas de rythme pour %s', async (_, fields) => {
    jobs = [{ ...JOB, ...fields }];
    open();
    await screen.findByRole('link', { name: 'Ouvrir le lien' });

    expect(screen.queryByLabelText('Limiter le rythme')).not.toBeInTheDocument();
  });

  it('montre les vidéos déjà trouvées pendant la recherche', async () => {
    jobs = [{ ...JOB, searching: true, counts: { ...COUNTS, total: 24 } }];
    videos = [{ ...VIDEO, step: 'waiting' }];
    open();

    expect(await screen.findByText(/24 vidéos trouvées, recherche en cours/)).toBeInTheDocument();
    expect(await screen.findByText('Première')).toBeInTheDocument();
    expect(screen.getByText('En attente de téléchargement')).toBeInTheDocument();
  });

  it('dit qu’une chaîne attend la fin de la précédente', async () => {
    jobs = [{ ...JOB, waiting_for_previous: true }];
    open();

    expect(await screen.findByText(/En attente de la chaîne précédente/)).toBeInTheDocument();
  });

  it('fait ressortir le téléchargement en cours en rouge et le suivant en jaune', async () => {
    jobs = [JOB];
    videos = [
      { ...VIDEO, id: 'a', step: 'waiting' },
      { ...VIDEO, id: 'b', step: 'downloading' },
      { ...VIDEO, id: 'c', step: 'waiting', is_next: true },
    ];
    open();

    expect(await screen.findByText('Téléchargement de l’audio')).toHaveStyle({ color: '#dc2626' });
    const [later, next] = screen.getAllByText('En attente de téléchargement');
    expect(next).toHaveStyle({ color: '#ca8a04' });
    expect(later).toHaveStyle({ color: '#6b7280' });
  });

  it('dit que la recherche interrompue a laissé ses vidéos de côté', async () => {
    jobs = [{ ...JOB, status: 'failed', error: 'Instagram refuse' }];
    videos = [{ ...VIDEO, status: 'failed', step: null, error: 'SEARCH_FAILED' }];
    open();

    expect(await screen.findByText('Recherche interrompue')).toBeInTheDocument();
  });

  it('met un travail en pause, puis le reprend', async () => {
    jobs = [{ ...JOB, counts: { ...COUNTS, total: 40, succeeded: 12 } }];
    videos = [{ ...VIDEO, status: 'failed', step: null, error: 'CANCELLED' }];
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Mettre en pause' }));

    const resume = await screen.findByRole('button', { name: 'Reprendre' });
    expect(calls).toContainEqual({ method: 'POST', url: '/api/jobs/j1/cancel', body: undefined });
    expect(screen.queryByText('Échoué')).not.toBeInTheDocument();
    // Le travail et sa vidéo.
    expect(screen.getAllByText('En pause')).toHaveLength(2);
    expect(screen.getByText(/12 transcrites/)).toBeInTheDocument();

    fireEvent.click(resume);

    expect(await screen.findByRole('button', { name: 'Mettre en pause' })).toBeInTheDocument();
    expect(calls).toContainEqual({ method: 'POST', url: '/api/jobs/j1/resume', body: undefined });
  });

  it('ne propose pas de mettre en pause un travail fini', async () => {
    jobs = [{ ...JOB, status: 'succeeded' }];
    open();
    await screen.findByRole('link', { name: 'Ouvrir le lien' });

    expect(screen.queryByRole('button', { name: 'Mettre en pause' })).not.toBeInTheDocument();
  });

  it('relance une seule vidéo en échec', async () => {
    jobs = [{ ...JOB, status: 'completed_with_failures', counts: { ...COUNTS, total: 3, failed: 2 } }];
    videos = [
      { ...VIDEO, status: 'succeeded', step: null },
      { ...VIDEO, id: 'v2', title: 'Ratée', status: 'failed', step: null, error: 'coupure' },
      { ...VIDEO, id: 'v3', title: 'En attente', step: 'waiting' },
    ];
    open();

    fireEvent.click(await screen.findByRole('button', { name: 'Relancer cette vidéo' }));

    await waitFor(() => expect(calls).toContainEqual({ method: 'POST', url: '/api/jobs/j1/videos/v2/retry', body: undefined }));
  });

  it('montre un doublon, la vidéo gardée et son texte', async () => {
    jobs = [{ ...JOB, platform: 'tiktok', status: 'succeeded', counts: { ...COUNTS, total: 3, duplicates: 2 } }];
    videos = [
      { ...VIDEO, id: 'v2', title: 'Recopiée', status: 'duplicate', step: null, original: { id: 'v1', platform: 'instagram', url: 'https://www.instagram.com/v/1', transcribed: true } },
    ];
    open();

    expect(await screen.findByText('Doublon')).toBeInTheDocument();
    expect(screen.getByText('Même vidéo déjà transcrite sur Instagram')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Voir la vidéo Instagram' })).toHaveAttribute('href', 'https://www.instagram.com/v/1');
    expect(screen.getByText(/3 vidéos · 2 doublons/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Lire le texte' }));
    expect(await screen.findByText('Bonjour à tous. Bienvenue.')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Annuler le doublon' }));
    await waitFor(() => expect(calls).toContainEqual({ method: 'POST', url: '/api/jobs/j1/videos/v2/retry', body: undefined }));
  });

  it('annule un doublon même quand le travail est en pause', async () => {
    jobs = [{ ...JOB, status: 'failed', error: 'CANCELLED', counts: { ...COUNTS, total: 3, duplicates: 1 } }];
    videos = [{ ...VIDEO, status: 'duplicate', step: null }];
    open();

    expect(await screen.findByRole('button', { name: 'Annuler le doublon' })).toBeInTheDocument();
  });

  it.each([
    [{ id: 'v1', platform: 'instagram', url: 'https://www.instagram.com/v/1', transcribed: false }, 'Même vidéo prise sur Instagram'],
    [null, 'Même vidéo déjà prise sur un autre réseau, purgée depuis'],
  ])('ne propose pas de texte tant que la vidéo gardée n’en a pas', async (original, label) => {
    jobs = [JOB];
    videos = [{ ...VIDEO, status: 'duplicate', step: null, original }];
    open();

    expect(await screen.findByText(label)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Lire le texte' })).not.toBeInTheDocument();
  });

  it('dit pourquoi la relance d’une vidéo est refusée', async () => {
    jobs = [{ ...JOB, status: 'completed_with_failures' }];
    videos = [{ ...VIDEO, status: 'failed', step: null, error: 'coupure' }];
    refusal = { code: 'NOTHING_TO_RETRY', message: 'nothing to retry', details: {} };
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Relancer cette vidéo' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('déjà relancé');
  });

  it.each([['CANCELLED', 'CANCELLED'], ['CANCELLED', 'coupure'], [null, 'SEARCH_FAILED']])(
    'ne relance pas à part une vidéo que son travail retient (%s, %s)',
    async (jobError, error) => {
      jobs = [{ ...JOB, status: 'failed', error: jobError }];
      videos = [{ ...VIDEO, status: 'failed', step: null, error }];
      open();
      await screen.findByRole('link', { name: 'Première' });

      expect(screen.queryByRole('button', { name: 'Relancer cette vidéo' })).not.toBeInTheDocument();
    },
  );

  it('dit pourquoi la relance est refusée', async () => {
    jobs = [{ ...JOB, status: 'failed', error: 'coupure' }];
    refusal = { code: 'NOTHING_TO_RETRY', message: 'nothing to retry', details: {} };
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Relancer' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('déjà relancé');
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

  it('nomme le service qui a transcrit la vidéo, et son modèle dans le texte', async () => {
    jobs = [{ ...JOB, status: 'succeeded' }];
    videos = [{ ...VIDEO, status: 'succeeded', step: null, transcribed_by: 'assemblyai' }];
    open();
    expect(await screen.findByText('Transcrite par AssemblyAI')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Lire le texte' }));

    expect(await screen.findByText(/Modèle universal-3-pro/)).toBeInTheDocument();
  });

  it('nomme les comptes bloqués, et eux seuls', async () => {
    const account = { platform: 'instagram', label: null, status: 'active', paused_until: null, created_at: '2026-12-22T10:00:00Z' };
    accounts = [
      { ...account, id: 'c1', label: 'Sain' },
      { ...account, id: 'c2', number: 2, paused_until: '2026-12-24T15:26:00Z' },
      { ...account, id: 'c3', created_at: '2026-12-23T10:00:00Z', platform: 'youtube', label: 'Perso', status: 'invalid' },
    ];
    open();

    const blocked = await screen.findByRole('list', { name: 'Comptes bloqués' });
    expect([...blocked.children].map((e) => e.textContent)).toEqual([
      expect.stringMatching(/^Instagram · Compte 2 : mis de côté jusqu’au 24\/12\/2026 .+, après 3 échecs de suite\.$/),
      'YouTube · Perso : connexion refusée, il ne sert plus.',
    ]);
    expect(screen.getByRole('link', { name: 'Gérer les comptes' })).toHaveAttribute('href', '/my-stack/social-accounts');
  });

  it('retire le bandeau dès la relance, qui réessaie le compte', async () => {
    const account = { id: 'c1', platform: 'youtube', label: 'Perso', status: 'active', created_at: '2026-12-22T10:00:00Z' };
    accounts = [{ ...account, paused_until: '2026-12-24T15:26:00Z' }];
    jobs = [{ ...JOB, status: 'failed', error: 'coupure' }];
    open();
    await screen.findByRole('list', { name: 'Comptes bloqués' });

    accounts = [{ ...account, paused_until: null }];
    fireEvent.click(screen.getByRole('button', { name: 'Relancer' }));

    await waitFor(() => expect(screen.queryByRole('list', { name: 'Comptes bloqués' })).not.toBeInTheDocument());
  });

  it('n’affiche aucun bandeau quand tous les comptes servent', async () => {
    accounts = [{ id: 'c1', platform: 'youtube', label: 'Sain', status: 'active', paused_until: null, created_at: '2026-12-22T10:00:00Z' }];
    jobs = [JOB];
    videos = [{ ...VIDEO, account_id: 'c1' }];
    open();

    expect(await screen.findByText('Téléchargement : Sain')).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Comptes bloqués' })).not.toBeInTheDocument();
  });

  it('nomme le compte qui a téléchargé chaque vidéo', async () => {
    const account = { platform: 'youtube', label: null, created_at: '2026-12-22T10:00:00Z' };
    accounts = [
      { ...account, id: 'c2', number: 2 },
      { ...account, id: 'c1', label: 'Perso' },
    ];
    jobs = [{ ...JOB, status: 'succeeded' }];
    videos = ['c1', 'c2', null, 'révoqué'].map((account_id, i) => ({ ...VIDEO, id: `v${i}`, account_id }));
    open();

    expect(await screen.findByText('Téléchargement : Perso')).toBeInTheDocument();
    expect(screen.getAllByText(/^Téléchargement : /).map((e) => e.textContent)).toEqual([
      'Téléchargement : Perso',
      'Téléchargement : Compte 2',
    ]);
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
    [[], /Aucune clé de transcription utilisable/],
    [[{ ...KEY, provider: 'speechmatics' }], /Aucune clé de transcription utilisable/],
    [[{ ...KEY, status: 'invalid' }], /clés de transcription sont refusées/],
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

  it('décompte le temps avant le prochain téléchargement', () => {
    vi.useFakeTimers({ now: new Date('2026-12-24T12:00:00Z') });
    const { rerender } = render(<NextDownload at="2026-12-24T12:06:05Z" />);
    expect(screen.getByRole('timer')).toHaveTextContent('Prochain téléchargement dans 6 min 05 s');

    act(() => vi.advanceTimersByTime(65_000));
    expect(screen.getByRole('timer')).toHaveTextContent('dans 5 min 00 s');
    act(() => vi.advanceTimersByTime(300_000));
    expect(screen.getByRole('timer')).toHaveTextContent('Prochain téléchargement imminent');

    rerender(<NextDownload at="2026-12-24T14:10:00Z" />);
    expect(screen.getByRole('timer')).toHaveTextContent('dans 2 h 03 min');
    vi.useRealTimers();
  });

  it('montre le décompte sur un travail en cours, et rien quand aucune vidéo n’attend', async () => {
    jobs = [
      { ...JOB, next_download_at: new Date(Date.now() + 90_000).toISOString() },
      { ...JOB, id: 'j2' },
    ];
    open();

    expect(await screen.findAllByRole('timer')).toHaveLength(1);
  });

  it('purge un travail après confirmation seulement, en disant ce qui sera perdu', async () => {
    jobs = [{ ...JOB, status: 'succeeded', counts: { ...COUNTS, total: 3, succeeded: 2 } }];
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    open();
    const purge = await screen.findByRole('button', { name: 'Purger' });

    fireEvent.click(purge);
    expect(confirm.mock.calls[0]?.[0]).toContain('3 vidéos et 2 textes');
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false);

    confirm.mockReturnValue(true);
    fireEvent.click(purge);
    expect(await screen.findByText(/Aucun travail/)).toBeInTheDocument();
    expect(calls).toContainEqual({ method: 'DELETE', url: '/api/jobs/j1', body: undefined });
  });

  it('ne propose pas de purger un travail en cours, et dit pourquoi une purge est refusée', async () => {
    jobs = [JOB, { ...JOB, id: 'j2', status: 'failed', error: 'CANCELLED' }];
    refusal = { code: 'JOB_BUSY', message: 'busy' };
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    open();

    fireEvent.click(await screen.findByRole('button', { name: 'Purger' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('se termine encore');
  });

  it('purge d’un coup les travaux réussis, sans toucher à ceux qu’on peut relancer', async () => {
    const done: Partial<Job> = { status: 'succeeded', counts: { ...COUNTS, succeeded: 1 } };
    jobs = [
      { ...JOB, ...done },
      { ...JOB, ...done, id: 'j2' },
      { ...JOB, id: 'j3', status: 'completed_with_failures' },
      { ...JOB, id: 'j4', status: 'failed', error: 'CANCELLED' },
    ];
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    open();

    fireEvent.click(await screen.findByRole('button', { name: 'Purger les 2 travaux réussis' }));

    await waitFor(() => expect(screen.queryByRole('button', { name: /travaux réussis/ })).toBeNull());
    expect(confirm.mock.calls[0]?.[0]).toContain('2 vidéos et 2 textes');
    expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.url)).toEqual(['/api/jobs/j1', '/api/jobs/j2']);
  });

  it('continue la purge malgré un travail déjà purgé ou refusé, et le signale', async () => {
    jobs = ['gone', 'busy', 'j3'].map((id) => ({ ...JOB, id, status: 'succeeded' as const }));
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    open();

    fireEvent.click(await screen.findByRole('button', { name: 'Purger les 3 travaux réussis' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('1 travail n’a pas pu être purgé');
    expect(jobs.map((job) => job.id)).toEqual(['gone', 'busy']);
  });
});
