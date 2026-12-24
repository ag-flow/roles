const ACCESS_REQUEST = '/oauth/authorize?';

/**
 * Page où revenir après la connexion : une demande d'accès en cours, sinon l'accueil.
 *
 * La valeur vient de l'URL. Comparer le début suffit parce qu'il fixe déjà le site et
 * la page : tout autre début, « //pirate.test » compris, ramène à l'accueil.
 */
export function loginReturn(value: unknown): string {
  return typeof value === 'string' && value.startsWith(ACCESS_REQUEST) ? value : '/';
}
