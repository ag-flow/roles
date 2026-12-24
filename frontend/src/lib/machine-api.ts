const MACHINE_ROUTES = ['/api/jobs', '/api/results', '/mcp', '/oauth/token'];

/**
 * Routes ouvertes aux programmes : le backend y vérifie lui-même la clé
 * d'API ou le jeton présenté. Liste fermée : le reste de l'API exige une session ici.
 */
export function isMachineApi(pathname: string): boolean {
  return MACHINE_ROUTES.some((route) => pathname === route || pathname.startsWith(`${route}/`));
}
