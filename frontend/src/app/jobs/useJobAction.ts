import { useState } from 'react';
import { useSWRConfig } from 'swr';
import { describeError } from '@/lib/api/client';

/** Lance une action sur un travail, puis relit ce qu'elle a pu changer à l'écran. */
export function useJobAction(jobId: string) {
  const { mutate } = useSWRConfig();
  const [sending, setSending] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);

  // La liste d'abord : purgé, le travail quitte l'écran et son détail n'est plus à relire.
  const refresh = async () => {
    await mutate(['jobs']);
    await mutate(['job', jobId]);
    // Relancer ou reprendre lève la mise de côté des comptes.
    await mutate(['credentials']);
  };

  const run = async (action: () => Promise<unknown>) => {
    setSending(true);
    setRefusal(null);
    try {
      await action();
      await refresh();
    } catch (e) {
      setRefusal(describeError(e));
    } finally {
      setSending(false);
    }
  };

  return { sending, refusal, refresh, run };
}
