// @vitest-environment node
import { NextRequest } from 'next/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { GET as discover } from '@/app/.well-known/[...path]/route';
import { POST as exchange } from '@/app/oauth/token/route';
import { isSignedIn } from '@/lib/session';

const sent: { url: string; init: RequestInit }[] = [];

beforeEach(() => {
  sent.length = 0;
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    sent.push({ url, init });
    return Response.json({ ok: true });
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const ask = (path: string) =>
  discover(new NextRequest(`https://site.test/.well-known/${path}`), { params: { path: path.split('/') } });

describe('isSignedIn', () => {
  const now = Date.now() / 1000;
  it.each([
    [null, false],
    [{ expiresAt: now - 1 }, false],
    [{ expiresAt: now + 60 }, true],
    [{}, true],
  ])('%j → %s', (session, expected) => {
    expect(isSignedIn(session)).toBe(expected);
  });
});

describe('Adresses OAuth publiques', () => {
  it.each(['oauth-protected-resource', 'oauth-protected-resource/mcp', 'oauth-authorization-server'])('sert %s', async (path) => {
    expect((await ask(path)).status).toBe(200);
    expect(sent[0]?.url).toBe(`http://backend:8000/.well-known/${path}`);
  });

  it.each(['autre', '../api/secrets'])('ne transmet pas %s', async (path) => {
    expect((await ask(path)).status).toBe(404);
    expect(sent).toEqual([]);
  });

  it('ne révèle pas l’adresse interne quand le backend ne répond pas', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.stubGlobal('fetch', async () => {
      throw new Error('ECONNREFUSED backend:8000');
    });

    const response = await ask('oauth-authorization-server');

    expect(response.status).toBe(502);
    expect(await response.text()).not.toContain('backend:8000');
  });

  it('transmet l’échange tel quel, sans la session du navigateur', async () => {
    const response = await exchange(
      new NextRequest('https://site.test/oauth/token', {
        method: 'POST',
        body: 'grant_type=refresh_token',
        headers: { 'content-type': 'application/x-www-form-urlencoded', cookie: 'session=1' },
      }),
    );

    const headers = new Headers(sent[0]?.init.headers);
    expect(response.status).toBe(200);
    expect(sent[0]?.url).toBe('http://backend:8000/oauth/token');
    expect(headers.get('content-type')).toBe('application/x-www-form-urlencoded');
    expect(headers.get('cookie')).toBeNull();
    expect(new TextDecoder().decode(sent[0]?.init.body as ArrayBuffer)).toBe('grant_type=refresh_token');
  });
});
