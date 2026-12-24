'use client';

import { useSearchParams } from 'next/navigation';
import { useState } from 'react';
import useSWR from 'swr';
import { describeError } from '@/lib/api/client';
import { answerAccessRequest, readAccessRequest } from '@/lib/api/oauth';

const LOCAL_HOSTS = ['localhost', '127.0.0.1'];

const buttonStyle = {
  flex: 1, padding: '0.75rem', fontSize: '1rem', borderRadius: 6, border: '1px solid #d1d5db',
  background: '#fff', color: '#111827', cursor: 'pointer',
};

/** « Autoriser cette application ? » : rien n'est accordé sans un clic. */
export function ConsentForm() {
  const query = useSearchParams().toString();
  const { data: request, error } = useSWR(['access-request', query], () => readAccessRequest(query), {
    shouldRetryOnError: false,
    revalidateOnFocus: false,
  });
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  const answer = async (approve: boolean) => {
    setBusy(true);
    setFailure(null);
    try {
      const { redirect_to } = await answerAccessRequest(query, approve);
      window.location.assign(redirect_to);
    } catch (e) {
      setFailure(describeError(e));
      setBusy(false);
    }
  };

  const problem = failure ?? (error ? describeError(error) : null);
  return (
    <main style={{ padding: '2rem 1rem', maxWidth: 480, margin: '2rem auto', overflowWrap: 'anywhere' }}>
      {problem && <p role="alert" style={{ color: '#b91c1c' }}>{problem}</p>}
      {!request && !error && <p>Vérification de la demande…</p>}
      {request && (
        <>
          <h1 style={{ fontSize: '1.375rem' }}>Autoriser {request.client_host} ?</h1>
          <p>
            Cette application pourra, au nom de <strong>{request.username}</strong> :
          </p>
          <ul>
            <li>envoyer des vidéos à transcrire, payées par tes clés de transcription ;</li>
            <li>lire tes travaux et leurs textes.</li>
          </ul>
          <p>Elle n’aura accès ni à tes secrets, ni à tes comptes de réseaux sociaux, ni à tes réglages.</p>
          <p>
            Tu seras ensuite renvoyé vers <strong>{request.redirect_host}</strong>.
          </p>
          {LOCAL_HOSTS.includes(request.redirect_host) && (
            <p style={{ background: '#fffbeb', border: '1px solid #fcd34d', borderRadius: 6, padding: 12 }}>
              C’est un programme de ton ordinateur. N’accepte que si tu viens de lancer la connexion toi-même.
            </p>
          )}
          <div style={{ display: 'flex', gap: 12, marginTop: '1.5rem' }}>
            <button type="button" disabled={busy} onClick={() => void answer(false)} style={buttonStyle}>
              Refuser
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void answer(true)}
              style={{ ...buttonStyle, background: '#2563eb', borderColor: '#2563eb', color: '#fff' }}
            >
              Autoriser
            </button>
          </div>
        </>
      )}
    </main>
  );
}
