/**
 * Session encore acceptée par le backend. Le cookie du site vit plus longtemps que le
 * jeton qu'il porte : passé cette date, chaque page s'ouvrirait sur un refus.
 */
export function isSignedIn(session: { expiresAt?: number } | null): boolean {
  if (!session) return false;
  return session.expiresAt === undefined || session.expiresAt * 1000 > Date.now();
}
