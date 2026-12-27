import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AddKeyModal } from '@/app/my-stack/transcription-services/AddKeyModal';

const SAVED = { id: 'sec-old', secret_type: 'openai-whisper', label: 'Clé du bureau' };
const calls: { method: string; url: string; body: unknown }[] = [];
let secrets: unknown[] = [];
let wallets: unknown[] = [];
let keyStatus = 201;
let walletsStatus = 200;

beforeEach(() => {
  calls.length = 0;
  secrets = [SAVED];
  wallets = [];
  keyStatus = 201;
  walletsStatus = 200;
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET';
    calls.push({ method, url, body: init.body ? JSON.parse(String(init.body)) : undefined });
    if (method === 'DELETE') return new Response(null, { status: 204 });
    if (url === '/api/wallets') return Response.json(wallets, { status: walletsStatus });
    if (method === 'GET') return Response.json(secrets);
    if (url === '/api/secrets') return Response.json({ id: 'sec-new' }, { status: 201 });
    return Response.json(keyStatus === 201 ? { id: 'key-1' } : { detail: 'clé refusée' }, {
      status: keyStatus,
    });
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

function open() {
  const onSaved = vi.fn();
  render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <AddKeyModal onClose={vi.fn()} onSaved={onSaved} />
    </SWRConfig>,
  );
  return onSaved;
}

async function typeNewKey() {
  fireEvent.click(await screen.findByRole('button', { name: 'Saisir une nouvelle clé' }));
  fireEvent.change(screen.getByLabelText('Service'), { target: { value: 'deepgram' } });
  fireEvent.change(screen.getByLabelText('Clé API'), { target: { value: ' dg-123 ' } });
  await waitFor(() => expect(screen.getByRole('button', { name: 'Ajouter' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter' }));
}

const posts = () => calls.filter((c) => c.method === 'POST');

describe('AddKeyModal', () => {
  it('propose les clés déjà enregistrées et ajoute celle qui est choisie', async () => {
    const onSaved = open();

    expect(await screen.findByRole('option', { name: /Clé du bureau/ })).toBeInTheDocument();
    expect(screen.queryByLabelText('Clé API')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ajouter' }));

    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(posts()).toHaveLength(1);
    expect(posts()[0]).toMatchObject({ body: { secret_id: 'sec-old' } });
  });

  it('ajoute la clé avec le rythme demandé', async () => {
    const onSaved = open();
    await screen.findByRole('option', { name: /Clé du bureau/ });
    fireEvent.click(screen.getByLabelText('Limiter le rythme'));
    fireEvent.change(screen.getByLabelText('Nombre de vidéos'), { target: { value: '3' } });
    fireEvent.change(screen.getByLabelText('Unité de la période'), { target: { value: '3600' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ajouter' }));

    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(posts()[0]).toMatchObject({ body: { rate_limit_jobs: 3, rate_limit_period_s: 5 * 3600 } });
  });

  it('saisit une nouvelle clé avec [+], sans quitter la fenêtre', async () => {
    const onSaved = open();
    await typeNewKey();

    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(posts()[0]).toMatchObject({
      url: '/api/secrets',
      body: { secret_type: 'deepgram', label: 'Deepgram', value: 'dg-123', wallet_id: null },
    });
    expect(posts()[1]).toMatchObject({
      url: '/api/transcription-keys',
      body: { secret_id: 'sec-new' },
    });
  });

  it('range la nouvelle clé dans le coffre quand il y en a un', async () => {
    wallets = [{ id: 'w1', label: 'Mon coffre' }];
    const onSaved = open();
    await typeNewKey();

    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(posts()[0]).toMatchObject({ body: { wallet_id: 'w1' } });
  });

  it('n’enregistre pas une nouvelle clé tant que les coffres sont illisibles', async () => {
    secrets = [];
    walletsStatus = 500;
    open();
    fireEvent.change(await screen.findByLabelText('Clé API'), { target: { value: 'k' } });

    expect(await screen.findByText(/Impossible de lire tes coffres/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ajouter' })).toBeDisabled();
  });

  it('ouvre directement la saisie quand aucune clé n’est enregistrée', async () => {
    secrets = [];
    open();

    expect(await screen.findByLabelText('Clé API')).toBeInTheDocument();
  });

  it.each([
    ['openai-whisper', 'OpenAI Whisper', 'platform.openai.com'],
    ['deepgram', 'Deepgram', 'console.deepgram.com'],
    ['assemblyai', 'AssemblyAI', 'www.assemblyai.com'],
  ])('donne le lien du site où créer la clé : %s', async (service, name, host) => {
    secrets = [];
    open();
    fireEvent.change(await screen.findByLabelText('Service'), { target: { value: service } });

    const link = screen.getByRole('link', { name: new RegExp(name) });
    expect(new URL(link.getAttribute('href') ?? '').host).toBe(host);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('ne propose que les services qui transcrivent, AssemblyAI en premier', async () => {
    secrets = [{ id: 's', secret_type: 'speechmatics', label: 'Clé inutilisable' }];
    open();

    const service = await screen.findByLabelText<HTMLSelectElement>('Service');
    expect([...service.options].map((o) => o.value)).toEqual([
      'assemblyai',
      'deepgram',
      'openai-whisper',
    ]);
    expect(service.value).toBe('assemblyai');
    expect(screen.queryByText(/Clé inutilisable/)).not.toBeInTheDocument();
  });

  it('revient à la liste en refermant la saisie', async () => {
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Saisir une nouvelle clé' }));
    fireEvent.click(screen.getByRole('button', { name: 'Fermer la saisie' }));

    expect(screen.queryByLabelText('Clé API')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ajouter' })).toBeEnabled();
  });

  it('ne garde pas une clé refusée et montre la raison', async () => {
    keyStatus = 400;
    const onSaved = open();
    await typeNewKey();

    expect(await screen.findByText(/clé refusée/)).toBeInTheDocument();
    expect(calls).toContainEqual(
      expect.objectContaining({ method: 'DELETE', url: '/api/secrets/sec-new' }),
    );
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('garde une clé déjà enregistrée même si le service la refuse', async () => {
    keyStatus = 400;
    open();
    await screen.findByRole('option', { name: /Clé du bureau/ });
    fireEvent.click(screen.getByRole('button', { name: 'Ajouter' }));

    expect(await screen.findByText(/clé refusée/)).toBeInTheDocument();
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(0);
  });
});
