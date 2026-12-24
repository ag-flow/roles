import { type NextRequest, NextResponse } from 'next/server';

export const BACKEND_URL =
  process.env.BACKEND_INTERNAL_URL ?? 'http://backend:8000';

const HOP_BY_HOP = new Set([
  'connection',
  'keep-alive',
  'transfer-encoding',
  'te',
  'trailer',
  'upgrade',
  'proxy-authenticate',
  'proxy-authorization',
  'host',
  'content-length', // fetch recompute
]);

/** En-têtes de la demande, sans ceux qui ne valent que pour sa connexion. */
export function forwardedHeaders(req: NextRequest): Headers {
  const headers = new Headers();
  for (const [k, v] of req.headers.entries()) {
    if (!HOP_BY_HOP.has(k.toLowerCase())) headers.set(k, v);
  }
  return headers;
}

/** Relaie la demande au backend et rend sa réponse telle quelle. */
export async function forwardTo(targetUrl: string, req: NextRequest, headers: Headers): Promise<NextResponse> {
  // Body : pour GET/HEAD, fetch refuse un body. Sinon on streame.
  const method = req.method.toUpperCase();
  const hasBody = method !== 'GET' && method !== 'HEAD';
  const init: RequestInit = {
    method,
    headers,
    body: hasBody ? await req.arrayBuffer() : undefined,
    redirect: 'manual',
    cache: 'no-store',
  };

  let backendResp: Response;
  try {
    backendResp = await fetch(targetUrl, init);
  } catch (err) {
    // Au journal seulement : ces réponses sont publiques, l'adresse interne ne l'est pas.
    console.error('backend unreachable', targetUrl, err);
    return NextResponse.json({ error: 'backend unreachable' }, { status: 502 });
  }

  const respHeaders = new Headers();
  for (const [k, v] of backendResp.headers.entries()) {
    if (!HOP_BY_HOP.has(k.toLowerCase())) respHeaders.set(k, v);
  }
  return new NextResponse(backendResp.body, {
    status: backendResp.status,
    statusText: backendResp.statusText,
    headers: respHeaders,
  });
}
