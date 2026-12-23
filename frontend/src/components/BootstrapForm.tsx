import { AuthButton } from '@/components/AuthButton';
import { AuthField } from '@/components/AuthField';

/** Inscription du premier compte, admin de l'instance. */
export function BootstrapForm({ action }: { action: (data: FormData) => Promise<void> }) {
  return (
    <form action={action}>
      <p style={{ color: '#666', marginBottom: '0.75rem' }}>
        Aucun compte n&apos;existe encore. Celui-ci sera l&apos;administrateur.
      </p>
      <AuthField
        label="Identifiant"
        name="username"
        autoComplete="username"
        minLength={2}
        maxLength={32}
      />
      <AuthField label="Email" name="email" type="email" autoComplete="email" maxLength={254} />
      <AuthField
        label="Mot de passe (12 caractères minimum)"
        name="password"
        type="password"
        autoComplete="new-password"
        minLength={12}
        maxLength={128}
      />
      <AuthField
        label="Confirmer le mot de passe"
        name="confirmation"
        type="password"
        autoComplete="new-password"
        minLength={12}
        maxLength={128}
      />
      <AuthButton label="Créer le compte administrateur" />
    </form>
  );
}
