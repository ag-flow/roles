import type { NextRequest } from 'next/server';
import { BACKEND_URL, forwardedHeaders, forwardTo } from '@/lib/backend-proxy';

export const dynamic = 'force-dynamic';

/**
 * Serveur MCP, ouvert aux programmes. Seul POST existe : le serveur est sans
 * session, un GET n'ouvrirait qu'un flux à jamais muet (Next répond 405).
 */
export async function POST(req: NextRequest) {
  const headers = forwardedHeaders(req);
  // La clé d'API seule fait foi : la session d'un navigateur n'a rien à faire ici.
  headers.delete('cookie');
  return forwardTo(`${BACKEND_URL}/mcp/`, req, headers);
}
