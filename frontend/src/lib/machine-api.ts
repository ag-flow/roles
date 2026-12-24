const MACHINE_ROUTES = ['/api/jobs', '/api/results', '/mcp'];

/**
 * Routes ouvertes aux programmes : le backend y accepte une clé d'API et
 * répond 401 sans elle. Liste fermée : le reste de l'API exige une session ici.
 */
export function isMachineApi(pathname: string): boolean {
  return MACHINE_ROUTES.some((route) => pathname === route || pathname.startsWith(`${route}/`));
}
