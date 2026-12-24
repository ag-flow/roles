/** Création du premier compte (côté serveur Next uniquement). */

export type BootstrapState = 'required' | 'done' | 'unavailable';
export type BootstrapError = 'mismatch' | 'invalid' | 'exists' | 'unavailable';

export const BOOTSTRAP_MESSAGES: Record<BootstrapError, string> = {
  mismatch: 'Les deux mots de passe sont différents.',
  invalid:
    'Saisie refusée : vérifiez l’identifiant (lettres, chiffres, point, tiret), l’email et le mot de passe (12 caractères minimum).',
  exists: 'Un compte existe déjà. Connectez-vous.',
  unavailable: 'Le service ne répond pas. Réessayez dans un instant.',
};

const REFUSED = 'Connexion refusée. Vérifiez l’identifiant et le mot de passe, ou réessayez plus tard.';

export interface FirstAccount {
  username: string;
  email: string;
  password: string;
  confirmation: string;
}

function endpoint(): string {
  const base =
    process.env.BACKEND_INTERNAL_URL ?? process.env.NEXT_PUBLIC_API_URL ?? 'http://backend:8000';
  return `${base}/api/auth/bootstrap`;
}

export async function getBootstrapState(): Promise<BootstrapState> {
  try {
    const resp = await fetch(endpoint(), { cache: 'no-store' });
    if (!resp.ok) return 'unavailable';
    const body = (await resp.json()) as { required: boolean };
    return body.required ? 'required' : 'done';
  } catch {
    return 'unavailable';
  }
}

/** Rend null si le compte est créé, sinon la raison du refus. */
export async function createFirstAccount({
  confirmation,
  ...account
}: FirstAccount): Promise<BootstrapError | null> {
  if (account.password !== confirmation) return 'mismatch';
  try {
    const resp = await fetch(endpoint(), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(account),
      cache: 'no-store',
    });
    if (resp.ok) return null;
    if (resp.status === 409) return 'exists';
    return resp.status === 422 ? 'invalid' : 'unavailable';
  } catch {
    return 'unavailable';
  }
}

/** Le code vient de l'URL : seul un code connu donne un message. */
export function bootstrapMessage(code: string | undefined): string | null {
  if (code === 'refused') return REFUSED;
  return code && Object.hasOwn(BOOTSTRAP_MESSAGES, code)
    ? BOOTSTRAP_MESSAGES[code as BootstrapError]
    : null;
}
