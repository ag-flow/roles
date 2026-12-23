'use client';

import { useEffect } from 'react';
import { useSession } from 'next-auth/react';
import type { ReactNode } from 'react';
import { wsManager } from '@/lib/ws/connection';

function buildWsUrl(token: string): string | null {
  // Pas d'adresse par défaut : `localhost` désignerait le poste du visiteur, et
  // la page lui enverrait le jeton de session (BUG-51).
  const apiUrl = process.env.NEXT_PUBLIC_API_URL;
  if (!apiUrl) return null;
  // http(s) → ws(s) en gardant le hostname/path
  return `${apiUrl.replace(/^http/, 'ws')}/ws?token=${encodeURIComponent(token)}`;
}

interface Props {
  children: ReactNode;
}

/**
 * Initialise la connexion WebSocket dès qu'une session authentifiée est
 * disponible. Le token JWT est passé en query param (le backend valide via
 * ``authenticate_websocket`` avant ``ws.accept()``).
 *
 * Au unmount (changement de page racine, déconnexion), ferme la WS et
 * stoppe le retry loop.
 *
 * Composant client : doit être rendu dans le layout root après un
 * ``<SessionProvider>`` (sinon ``useSession`` ne fonctionne pas).
 */
export function WebSocketProvider({ children }: Props) {
  const { data: session, status } = useSession();
  const accessToken =
    status === 'authenticated' ? session?.accessToken : undefined;

  useEffect(() => {
    const url = accessToken ? buildWsUrl(accessToken) : null;
    if (url === null) return;
    wsManager.connect(url);
    return () => {
      wsManager.disconnect();
    };
  }, [accessToken]);

  return <>{children}</>;
}
