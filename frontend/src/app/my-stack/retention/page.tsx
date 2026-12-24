'use client';

import useSWR from 'swr';
import { describeError } from '@/lib/api/client';
import { getRetention } from '@/lib/api/retention';
import { RetentionForm } from './RetentionForm';

export default function RetentionPage() {
  const { data, error, mutate } = useSWR(['retention'], () => getRetention());

  if (error) return <p style={{ color: '#dc2626' }}>{describeError(error)}</p>;
  if (!data) return <p>Chargement…</p>;

  return (
    <>
      <p style={{ color: '#6b7280', fontSize: 14 }}>
        Ces durées valent pour tout le serveur, dès l’enregistrement. Le nettoyage des audios passe
        régulièrement, celui des textes une fois par nuit.
      </p>
      <RetentionForm saved={data} canEdit={data.can_edit} onSaved={() => mutate()} />
    </>
  );
}
