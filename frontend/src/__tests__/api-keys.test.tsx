import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import ApiKeysPage from '@/app/my-stack/api-keys/page';
import { isMachineApi } from '@/lib/machine-api';

const KEY = {
  id: 'k1', name: 'n8n', prefix: 'roles_abc123', created_at: '2026-12-24T10:00:00Z', last_used_at: null,
};
let keys: (typeof KEY)[] = [];
const calls: string[] = [];

beforeEach(() => {
  keys = [];
  calls.length = 0;
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET';
    calls.push(`${method} ${url}`);
    if (url === '/api/oauth/apps') return Response.json([]);
    if (method === 'DELETE') {
      keys = [];
      return new Response(null, { status: 204 });
    }
    if (method === 'POST') {
      keys = [KEY];
      return Response.json({ ...KEY, key: 'roles_abc123secret' }, { status: 201 });
    }
    return Response.json(keys);
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function open() {
  render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <ApiKeysPage />
    </SWRConfig>,
  );
}

describe('Clés d’API', () => {
  it('montre la clé à la création, puis plus jamais', async () => {
    open();
    fireEvent.change(await screen.findByLabelText('Nom de la clé'), { target: { value: 'n8n' } });
    fireEvent.click(screen.getByRole('button', { name: 'Créer la clé' }));

    expect(await screen.findByLabelText('Nouvelle clé d’API')).toHaveValue('roles_abc123secret');
    fireEvent.click(screen.getByRole('button', { name: 'J’ai copié la clé' }));

    expect(document.body.innerHTML).not.toContain('roles_abc123secret');
    expect(await screen.findByText(/jamais utilisée/)).toBeInTheDocument();
  });

  it('ne crée qu’une clé sur un double clic', async () => {
    open();
    fireEvent.change(await screen.findByLabelText('Nom de la clé'), { target: { value: 'n8n' } });
    const create = screen.getByRole('button', { name: 'Créer la clé' });
    fireEvent.click(create);
    fireEvent.click(create);

    await screen.findByLabelText('Nouvelle clé d’API');
    expect(calls.filter((c) => c.startsWith('POST'))).toHaveLength(1);
  });

  it('supprime une clé après confirmation seulement', async () => {
    keys = [KEY];
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    open();
    const remove = await screen.findByRole('button', { name: 'Supprimer la clé n8n' });

    fireEvent.click(remove);
    expect(calls).not.toContain('DELETE /api/api-keys/k1');

    confirm.mockReturnValue(true);
    fireEvent.click(remove);
    await waitFor(() => expect(screen.getByText('Aucune clé.')).toBeInTheDocument());
    expect(calls).toContain('DELETE /api/api-keys/k1');
  });
});

describe('isMachineApi', () => {
  it.each(['/api/jobs', '/api/jobs/123', '/api/results/123', '/mcp', '/oauth/token'])('laisse passer %s', (path) => {
    expect(isMachineApi(path)).toBe(true);
  });

  it.each(['/api/secrets', '/api/api-keys', '/api/jobsecrets', '/jobs', '/mcpx', '/oauth/authorize', '/api/oauth/request', '/'])('protège %s', (path) => {
    expect(isMachineApi(path)).toBe(false);
  });
});
