import type { NextRequest } from 'next/server';
import { BACKEND_URL, forwardedHeaders, forwardTo } from '@/lib/backend-proxy';

export const dynamic = 'force-dynamic';

/** Échange d'un code ou d'un jeton, appelé par les serveurs de Claude. */
export async function POST(req: NextRequest) {
  const headers = forwardedHeaders(req);
  // Le code ou le jeton présenté fait seul foi, jamais la session d'un navigateur.
  headers.delete('cookie');
  return forwardTo(`${BACKEND_URL}/oauth/token`, req, headers);
}
