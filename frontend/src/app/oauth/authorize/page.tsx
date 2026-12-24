import { ConsentForm } from './ConsentForm';

// Les paramètres de la demande ne sont connus qu'à chaque visite.
export const dynamic = 'force-dynamic';

export default function AuthorizePage() {
  return <ConsentForm />;
}
