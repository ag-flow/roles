import { AuthError } from 'next-auth';
import { redirect } from 'next/navigation';
import { isKeycloakEnabled, isLocalAuthEnabled, signIn } from '@/auth';
import { AuthButton } from '@/components/AuthButton';
import { AuthField } from '@/components/AuthField';
import { BootstrapForm } from '@/components/BootstrapForm';
import { loginReturn } from '@/lib/login-return';
import { bootstrapMessage, createFirstAccount, getBootstrapState } from '@/lib/bootstrap';

// Lit les env vars (AUTH_LOCAL_ENABLED, KEYCLOAK_ISSUER_URL) à chaque requête
// plutôt qu'au build. Sinon le rendu SSG du build CI fige la page sur
// l'état où aucune méthode d'auth n'est configurée.
export const dynamic = 'force-dynamic';

async function loginWithKeycloak(data: FormData) {
  'use server';
  await signIn('keycloak', { redirectTo: loginReturn(data.get('retour')) });
}

async function loginLocally(data: FormData) {
  'use server';
  const redirectTo = loginReturn(data.get('retour'));
  try {
    await signIn('local-admin', {
      username: String(data.get('username') ?? ''),
      password: String(data.get('password') ?? ''),
      redirectTo,
    });
  } catch (error) {
    // Une connexion réussie lève aussi, pour rediriger : seul un refus s'arrête ici.
    if (!(error instanceof AuthError)) throw error;
    redirect(`/login?${new URLSearchParams({ erreur: 'refused', retour: redirectTo })}`);
  }
}

async function register(data: FormData) {
  'use server';
  const field = (name: string) => String(data.get(name) ?? '');
  const error = await createFirstAccount({
    username: field('username'),
    email: field('email'),
    password: field('password'),
    confirmation: field('confirmation'),
  });
  if (error) redirect(`/login?erreur=${error}`);
  await loginLocally(data);
}

export default async function LoginPage({
  searchParams,
}: {
  searchParams: { erreur?: string; retour?: string };
}) {
  const state = isLocalAuthEnabled ? await getBootstrapState() : 'done';
  const message = bootstrapMessage(state === 'unavailable' ? 'unavailable' : searchParams.erreur);
  const bootstrap = state === 'required';
  const back = <input type="hidden" name="retour" value={loginReturn(searchParams.retour)} />;

  return (
    <main
      style={{
        padding: '2rem',
        maxWidth: 480,
        margin: '4rem auto',
        fontFamily: 'system-ui, sans-serif',
      }}
    >
      <h1>{bootstrap ? 'Créer le compte administrateur' : 'Connexion à Role Builder'}</h1>

      {message && (
        <p role="alert" style={{ color: '#dc2626' }}>
          {message}
        </p>
      )}

      {bootstrap && <BootstrapForm action={register} />}

      {!bootstrap && isKeycloakEnabled && (
        <form action={loginWithKeycloak} style={{ marginBottom: '2rem' }}>
          {back}
          <AuthButton label="Se connecter avec Keycloak" color="#1f883d" />
        </form>
      )}

      {!bootstrap && isLocalAuthEnabled && (
        <form action={loginLocally}>
          {back}
          <AuthField label="Identifiant" name="username" autoComplete="username" />
          <AuthField
            label="Mot de passe"
            name="password"
            type="password"
            autoComplete="current-password"
          />
          <AuthButton label="Se connecter" />
        </form>
      )}

      {!isKeycloakEnabled && !isLocalAuthEnabled && (
        <p style={{ color: '#dc2626' }}>
          Aucune méthode d&apos;authentification n&apos;est configurée. Définissez
          KEYCLOAK_ISSUER_URL, ou activez les comptes locaux (AUTH_LOCAL_ENABLED).
        </p>
      )}
    </main>
  );
}
