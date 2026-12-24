/**
 * Proxy générique frontend → backend.
 *
 * Toutes les requêtes ``/api/*`` reçues côté Next.js (sauf ``/api/auth/*``
 * qui est géré par le route handler [...nextauth] plus spécifique) sont
 * forwardées au backend FastAPI sur ``BACKEND_INTERNAL_URL`` avec un header
 * ``Authorization: Bearer <session.accessToken>`` injecté côté serveur.
 *
 * Pourquoi un proxy plutôt que des appels directs côté client ?
 *  - Le client (browser) n'a pas accès au accessToken stocké dans le cookie
 *    NextAuth (HttpOnly).
 *  - On évite d'exposer un endpoint ``/api/session-token`` qui sortirait
 *    le token côté JS.
 *  - Le backend reste joignable seulement depuis le LAN/réseau Docker —
 *    pas besoin d'un sous-domaine api-* exposé via Cloudflare Tunnel.
 *
 * Le proxy ne touche pas aux bodies (binaire ou JSON, peu importe). Il
 * propage les query params, le method, et la plupart des headers (sauf
 * ``host``/``connection`` qui sont réécrits par fetch).
 */

import type { NextRequest } from 'next/server';
import { auth } from '@/auth';
import { BACKEND_URL, forwardedHeaders, forwardTo } from '@/lib/backend-proxy';

export const dynamic = 'force-dynamic';

async function forward(req: NextRequest, ctx: { params: { path: string[] } }) {
  const session = await auth();
  const path = ctx.params.path?.join('/') ?? '';
  const headers = forwardedHeaders(req);
  if (session?.accessToken) {
    headers.set('Authorization', `Bearer ${session.accessToken}`);
  }
  return forwardTo(`${BACKEND_URL}/api/${path}${req.nextUrl.search}`, req, headers);
}

export const GET = forward;
export const POST = forward;
export const PUT = forward;
export const PATCH = forward;
export const DELETE = forward;
export const HEAD = forward;
export const OPTIONS = forward;
