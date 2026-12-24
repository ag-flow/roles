import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { KeyRateLimit } from '@/app/my-stack/transcription-services/KeyRateLimit';
import type { TranscriptionKey } from '@/lib/types';

const bodies: unknown[] = [];
let status = 200;

beforeEach(() => {
  bodies.length = 0;
  status = 200;
  vi.stubGlobal('fetch', async (_url: string, init: RequestInit = {}) => {
    bodies.push(JSON.parse(String(init.body)));
    return Response.json(status === 200 ? {} : { detail: 'panne' }, { status });
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

function open(jobs: number | null, period: number | null) {
  const onChanged = vi.fn();
  const keyData = { id: 'k1', rate_limit_jobs: jobs, rate_limit_period_s: period } as TranscriptionKey;
  render(<KeyRateLimit keyData={keyData} onChanged={onChanged} />);
  return onChanged;
}

const save = () => screen.getByRole('button', { name: 'Enregistrer le rythme' });

describe('Rythme d’une clé', () => {
  it('propose 1 vidéo toutes les 5 minutes et l’enregistre', async () => {
    const onChanged = open(null, null);
    expect(screen.queryByLabelText('Nombre de vidéos')).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Limiter le rythme'));
    fireEvent.click(save());

    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(bodies).toEqual([{ rate_limit_jobs: 1, rate_limit_period_s: 300 }]);
  });

  it.each([
    [5400, '90', '60'],
    [7200, '2', '3600'],
    [172800, '2', '86400'],
  ])('relit une période de %i secondes dans l’unité la plus lisible', (period, every, unit) => {
    open(4, period);

    expect(screen.getByLabelText('Nombre de vidéos')).toHaveValue(4);
    expect(screen.getByLabelText('Durée de la période')).toHaveValue(Number(every));
    expect(screen.getByLabelText('Unité de la période')).toHaveValue(unit);
  });

  it('retire la limite quand on décoche', async () => {
    const onChanged = open(1, 300);
    fireEvent.click(screen.getByLabelText('Limiter le rythme'));
    fireEvent.click(save());

    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(bodies).toEqual([{ rate_limit_jobs: null, rate_limit_period_s: null }]);
  });

  it.each(['', '0', '1.5', '-1', '1001'])('refuse « %s » vidéos', (jobs) => {
    open(1, 300);
    fireEvent.change(screen.getByLabelText('Nombre de vidéos'), { target: { value: jobs } });

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(save()).toBeDisabled();
  });

  it('garde la saisie et montre la raison quand l’enregistrement échoue', async () => {
    status = 500;
    open(1, 300);
    fireEvent.change(screen.getByLabelText('Durée de la période'), { target: { value: '10' } });
    fireEvent.click(save());

    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.getByLabelText('Durée de la période')).toHaveValue(10);
  });
});
