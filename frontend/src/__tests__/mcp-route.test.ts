// @vitest-environment node
import { NextRequest } from 'next/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/auth', () => ({ auth: async () => ({ accessToken: 'jeton-de-session' }) }));

import * as route from '@/app/mcp/route';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('/mcp', () => {
  it('transmet la demande avec la clé du programme, jamais la session', async () => {
    const sent: { url: string; init: RequestInit }[] = [];
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      sent.push({ url, init });
      return Response.json({ jsonrpc: '2.0' }, { headers: { 'mcp-protocol-version': 'x' } });
    });
    const request = new NextRequest('https://site.test/mcp', {
      method: 'POST',
      body: '{"method":"tools/list"}',
      headers: { authorization: 'Bearer roles_abc', cookie: 'session=1' },
    });

    const response = await route.POST(request);

    const headers = new Headers(sent[0]?.init.headers);
    expect(sent[0]?.url).toBe('http://backend:8000/mcp/');
    expect(headers.get('authorization')).toBe('Bearer roles_abc');
    expect(headers.get('cookie')).toBeNull();
    expect(new TextDecoder().decode(sent[0]?.init.body as ArrayBuffer)).toBe('{"method":"tools/list"}');
    expect(response.status).toBe(200);
    expect(response.headers.get('mcp-protocol-version')).toBe('x');
  });

  it('n’ouvre pas de flux permanent', () => {
    expect(Object.keys(route)).not.toContain('GET');
  });
});
