// Côté client (browser), tous les appels passent par le proxy Next.js
// (cf. ``app/api/[...path]/route.ts``) qui injecte le Bearer token de la
// session NextAuth côté serveur. ``API_BASE=''`` → URL relative same-origin.
//
// Côté SSR (Server Components), un caller qui veut taper directement le
// backend doit utiliser ``BACKEND_INTERNAL_URL`` + un fetch manuel avec le
// token de ``auth()`` (cf. usage dans ``app/page.tsx``).
const API_BASE = '';

export class ApiError extends Error {
  constructor(
    public status: number,
    public body: string,
  ) {
    super(`API error ${status}: ${body}`);
  }
}

const REASONS: Record<string, string> = {
  UNSUPPORTED_PLATFORM: 
    'ce lien n’est ni YouTube, ni Instagram, ni TikTok, ni celui d’un fichier vidéo : il faut l’adresse du fichier, pas celle de la page',
  INVALID_URL: 'ce lien n’est pas une adresse valide',
  JOB_BUSY: 'un téléchargement ou une transcription se termine encore, réessaie dans un instant',
  NOTHING_TO_CANCEL: 'ce travail est déjà fini',
  NOTHING_TO_RESUME: 'ce travail n’est pas en pause',
  NOTHING_TO_RETRY: 'rien à relancer, ce travail est peut-être déjà relancé',
};

/** Message lisible d'un refus du backend. */
export function describeError(e: unknown): string {
  if (!(e instanceof ApiError)) return String(e);
  try {
    const { detail } = JSON.parse(e.body) as { detail: unknown };
    if (typeof detail === 'string') return `Refusé : ${detail}`;
    const { code, message } = detail as { code?: string; message?: string };
    const reason = (code && REASONS[code]) ?? message;
    return reason ? `Refusé : ${reason}` : `Refusé (${e.status})`;
  } catch {
    return `Refusé (${e.status})`;
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...init.headers,
    },
  });
  if (!resp.ok) {
    const body = await resp.text();
    throw new ApiError(resp.status, body);
  }
  if (resp.status === 204) {
    return undefined as T;
  }
  return resp.json();
}

/**
 * Variante client-side qui injecte un Bearer token Keycloak.
 *
 * Le SSR (Server Components, route handlers) peut récupérer la session via `auth()`
 * et passer `session.accessToken` ; côté client, le caller récupère la session via
 * `useSession()` puis appelle ce helper.
 */
export async function apiFetchWithToken<T>(
  path: string,
  accessToken: string | undefined,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  if (accessToken) {
    headers.set('Authorization', `Bearer ${accessToken}`);
  }
  if (!headers.has('Content-Type') && init.body) {
    headers.set('Content-Type', 'application/json');
  }

  const apiUrl = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000';
  const resp = await fetch(`${apiUrl}${path}`, { ...init, headers });

  if (!resp.ok) {
    const body = await resp.text();
    throw new ApiError(resp.status, body);
  }
  if (resp.status === 204) {
    return undefined as T;
  }
  return resp.json();
}
