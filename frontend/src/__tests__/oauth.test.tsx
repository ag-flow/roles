import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ConsentForm } from '@/app/oauth/authorize/ConsentForm';
import { ConnectedApps } from '@/app/my-stack/api-keys/ConnectedApps';
import { loginReturn } from '@/lib/login-return';

const QUERY = 'client_id=https%3A%2F%2Fclaude.ai%2Foauth%2Fx&state=a%2Bb';
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(QUERY) }));

const REQUEST = { client_host: 'claude.ai', redirect_host: 'claude.ai', username: 'gael' };
const APP = {
  id: 'g1', client_name: 'Claude', client_id: 'https://claude.ai/oauth/x', created_at: '2026-12-24T10:00:00Z', last_used_at: null,
};
let calls: { call: string; body: unknown }[] = [];
let answers: Record<string, () => Response> = {};
const assign = vi.fn();

beforeEach(() => {
  calls = [];
  answers = { GET: () => Response.json(REQUEST), POST: () => Response.json({ redirect_to: 'https://claude.ai/retour?code=1' }) };
  assign.mockReset();
  vi.stubGlobal('location', { ...window.location, assign });
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET';
    calls.push({ call: `${method} ${url}`, body: init.body ? JSON.parse(String(init.body)) : null });
    return answers[method]!();
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const show = (page: JSX.Element) =>
  render(<SWRConfig value={{ provider: () => new Map() }}>{page}</SWRConfig>);

describe('Page d’accord', () => {
  it.each([['Autoriser', true], ['Refuser', false]])('« %s » envoie la réponse puis revient à l’application', async (name, approve) => {
    show(<ConsentForm />);
    fireEvent.click(await screen.findByRole('button', { name }));

    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://claude.ai/retour?code=1'));
    expect(calls.at(-1)).toEqual({ call: `POST /api/oauth/request?${QUERY}`, body: { approve } });
  });

  it('n’accorde rien sans clic, et dit qui demande et au nom de qui', async () => {
    show(<ConsentForm />);

    expect(await screen.findByRole('heading', { name: 'Autoriser claude.ai ?' })).toBeInTheDocument();
    expect(screen.getByText('gael')).toBeInTheDocument();
    expect(screen.queryByText(/programme de ton ordinateur/)).toBeNull();
    expect(calls.filter(({ call }) => call.startsWith('POST'))).toEqual([]);
  });

  it('prévient quand le retour se fait vers l’ordinateur', async () => {
    answers.GET = () => Response.json({ ...REQUEST, redirect_host: 'localhost' });
    show(<ConsentForm />);

    expect(await screen.findByText(/programme de ton ordinateur/)).toBeInTheDocument();
  });

  it('montre le refus d’une demande douteuse, sans bouton ni redirection', async () => {
    answers.GET = () => Response.json({ detail: { code: 'INVALID_ACCESS_REQUEST', message: 'adresse refusée' } }, { status: 400 });
    show(<ConsentForm />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Refusé : adresse refusée');
    expect(screen.queryByRole('button')).toBeNull();
    expect(assign).not.toHaveBeenCalled();
  });
});

describe('Applications autorisées', () => {
  it('donne l’adresse à copier dans Claude', async () => {
    answers.GET = () => Response.json([]);
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    show(<ConnectedApps />);
    const address = `${window.location.origin}/mcp`;

    expect(await screen.findByLabelText('Adresse du MCP')).toHaveValue(address);
    fireEvent.click(screen.getByRole('button', { name: 'Copier' }));

    expect(await screen.findByRole('button', { name: 'Copié' })).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith(address);
  });

  it('retire un accès après confirmation seulement', async () => {
    let apps = [APP];
    answers = { GET: () => Response.json(apps), DELETE: () => { apps = []; return new Response(null, { status: 204 }); } };
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    show(<ConnectedApps />);
    const revoke = await screen.findByRole('button', { name: 'Retirer l’accès de Claude' });

    fireEvent.click(revoke);
    expect(calls.map(({ call }) => call)).toEqual(['GET /api/oauth/apps']);

    confirm.mockReturnValue(true);
    fireEvent.click(revoke);
    expect(await screen.findByText('Aucune application.')).toBeInTheDocument();
    expect(calls.map(({ call }) => call)).toContain('DELETE /api/oauth/apps/g1');
  });
});

describe('loginReturn', () => {
  it('revient à la demande d’accès', () => {
    expect(loginReturn('/oauth/authorize?state=1')).toBe('/oauth/authorize?state=1');
  });

  it.each([undefined, null, '', '/my-stack', 'https://pirate.test/oauth/authorize?', '//pirate.test', '/oauth/authorize.pirate', ['/oauth/authorize?']])(
    'ramène à l’accueil pour %s',
    (value) => {
      expect(loginReturn(value)).toBe('/');
    },
  );
});
