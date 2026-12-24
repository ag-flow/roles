import { auth } from '@/auth';
import { isMachineApi } from '@/lib/machine-api';
import { isSignedIn } from '@/lib/session';

export default auth((req) => {
  const isLoginPage = req.nextUrl.pathname.startsWith('/login');
  if (!isSignedIn(req.auth) && !isLoginPage && !isMachineApi(req.nextUrl.pathname)) {
    // Un appel d'API suivrait la redirection et lirait la page de connexion
    // comme une réponse réussie.
    if (req.nextUrl.pathname.startsWith('/api/')) {
      return Response.json({ detail: 'session expirée, reconnecte-toi' }, { status: 401 });
    }
    const loginUrl = new URL('/login', req.nextUrl.origin);
    // Seule page où la demande serait perdue : Claude attend la réponse.
    if (req.nextUrl.pathname === '/oauth/authorize') {
      loginUrl.searchParams.set('retour', req.nextUrl.pathname + req.nextUrl.search);
    }
    return Response.redirect(loginUrl);
  }
});

export const config = {
  matcher: [
    // Exclure : assets Next, api/auth, favicon, fichiers statiques
    '/((?!_next/static|_next/image|api/auth|favicon.ico|.*\\.).*)',
  ],
};
