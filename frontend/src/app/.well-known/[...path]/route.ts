import { type NextRequest, NextResponse } from 'next/server';
import { BACKEND_URL, forwardedHeaders, forwardTo } from '@/lib/backend-proxy';

export const dynamic = 'force-dynamic';

// Liste fermée : ces adresses sont publiques, rien d'autre du backend ne doit l'être par là.
const DISCOVERY = new Set([
  'oauth-protected-resource',
  'oauth-protected-resource/mcp',
  'oauth-authorization-server',
]);

/** Découverte OAuth : par où Claude demande un accès au MCP. */
export async function GET(req: NextRequest, { params }: { params: { path: string[] } }) {
  const path = params.path.join('/');
  if (!DISCOVERY.has(path)) return NextResponse.json({ detail: 'not found' }, { status: 404 });
  const headers = forwardedHeaders(req);
  headers.delete('cookie');
  return forwardTo(`${BACKEND_URL}/.well-known/${path}`, req, headers);
}
