'use client';

import { useState } from 'react';
import { describeError } from '@/lib/api/client';
import { resetSpend } from '@/lib/api/transcription-keys';
import type { TranscriptionKey } from '@/lib/types';

interface Props {
  keyData: TranscriptionKey;
  onReset: () => Promise<unknown>;
}

export function ResetSpendButton({ keyData, onReset }: Props) {
  const [confirming, setConfirming] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const disabled = sending || keyData.current_month_spend_usd === 0;

  const reset = async () => {
    setSending(true);
    setError(null);
    try {
      await resetSpend(keyData.id);
      await onReset();
    } catch (e) {
      setError(describeError(e));
    } finally {
      setSending(false);
      setConfirming(false);
    }
  };

  return (
    <>
      {error !== null && <span role="alert" style={{ color: '#dc2626' }}>{error}</span>}
      <button
        type="button"
        // Deux clics : le montant est perdu, et le plafond laisse de nouveau tout dépenser.
        onClick={() => (confirming ? void reset() : setConfirming(true))}
        disabled={disabled}
        style={{
          padding: '4px 10px', fontSize: 13, border: '1px solid #d1d5db', borderRadius: 4, background: 'white',
          color: confirming ? '#b91c1c' : '#374151', cursor: disabled ? 'default' : 'pointer', opacity: disabled ? 0.5 : 1,
        }}
      >
        {confirming ? 'Confirmer la remise à zéro' : 'Remettre à zéro'}
      </button>
    </>
  );
}
