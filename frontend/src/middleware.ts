import { auth } from '@/auth';
import { isMachineApi } from '@/lib/machine-api';

export default auth((req) => {
  const isLoginPage = req.nextUrl.pathname.startsWith('/login');
  if (!req.auth && !isLoginPage && !isMachineApi(req.nextUrl.pathname)) {
    // Un appel d'API suivrait la redirection et lirait la page de connexion
    // comme une réponse réussie.
    if (req.nextUrl.pathname.startsWith('/api/')) {
      return Response.json({ detail: 'session expirée, reconnecte-toi' }, { status: 401 });
    }
    const loginUrl = new URL('/login', req.nextUrl.origin);
    return Response.redirect(loginUrl);
  }
});

export const config = {
  matcher: [
    // Exclure : assets Next, api/auth, favicon, fichiers statiques
    '/((?!_next/static|_next/image|api/auth|favicon.ico|.*\\.).*)',
  ],
};
