'use client';

import Link from 'next/link';
import { useState } from 'react';
import type { FormEvent } from 'react';
import useSWR from 'swr';
import { describeError } from '@/lib/api/client';
import { listJobs, submitJob } from '@/lib/api/jobs';
import { BlockedAccounts } from './BlockedAccounts';
import { JobRow } from './JobRow';
import { MissingKeyNotice } from './MissingKeyNotice';
import { PurgeAll } from './PurgeAll';
import { REFRESH_MS } from './labels';

export default function JobsPage() {
  const { data: jobs, error, mutate } = useSWR(['jobs'], () => listJobs(), {
    refreshInterval: (latest) =>
      latest?.some((job) => job.status === 'in_progress') ? REFRESH_MS : 0,
  });
  const [url, setUrl] = useState('');
  const [sending, setSending] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);

  const send = async (e: FormEvent) => {
    e.preventDefault();
    setSending(true);
    setRefusal(null);
    try {
      await submitJob(url.trim());
      setUrl('');
      await mutate();
    } catch (err) {
      setRefusal(describeError(err));
    } finally {
      setSending(false);
    }
  };

  const ready = url.trim() !== '' && !sending;

  return (
    <main style={{ padding: '1rem clamp(1rem, 2vw, 2rem)' }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'flex-end', gap: '12px 40px', marginBottom: 20 }}>
        <div>
          <Link href="/" style={{ fontSize: '0.875rem', color: '#6b7280', textDecoration: 'none' }}>
            ← Retour
          </Link>
          <h1 style={{ margin: '0.25rem 0 0', fontSize: '1.5rem' }}>Travaux</h1>
        </div>

        <form onSubmit={(e) => void send(e)} style={{ flex: '1 1 320px', maxWidth: 960 }}>
          <label htmlFor="job-url" style={{ display: 'block', marginBottom: 4, fontSize: 13, fontWeight: 500 }}>
            Lien d’une vidéo ou d’une chaîne (YouTube, Instagram, TikTok), ou lien direct d’un fichier vidéo (MP4, MPEG…)
          </label>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <input
              id="job-url"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://www.youtube.com/watch?v=…"
              style={{ flex: '1 1 260px', padding: '8px 10px', fontSize: 14, border: '1px solid #d1d5db', borderRadius: 4 }}
            />
            <button
              type="submit"
              disabled={!ready}
              style={{
                padding: '8px 16px', fontSize: 14, border: 'none', borderRadius: 4, color: 'white',
                background: ready ? '#2563eb' : '#93b4f5', cursor: ready ? 'pointer' : 'default',
              }}
            >
              {sending ? 'Envoi…' : 'Envoyer'}
            </button>
          </div>
          {refusal && <p role="alert" style={{ margin: '8px 0 0', color: '#b91c1c', fontSize: 13 }}>{refusal}</p>}
        </form>
      </div>

      <MissingKeyNotice />
      <BlockedAccounts />

      {error && <p style={{ color: '#b91c1c' }}>{describeError(error)}</p>}
      {!jobs && !error && <p style={{ color: '#6b7280' }}>Chargement…</p>}
      {jobs?.length === 0 && <p style={{ color: '#6b7280' }}>Aucun travail pour l’instant.</p>}
      {jobs && <PurgeAll jobs={jobs} onPurged={() => mutate()} />}
      <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
        {jobs?.map((job, index) => <JobRow key={job.id} job={job} defaultOpen={index === 0} />)}
      </ul>
    </main>
  );
}
