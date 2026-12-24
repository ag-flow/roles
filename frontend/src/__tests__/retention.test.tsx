import { fireEvent, render, screen } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import RetentionPage from '@/app/my-stack/retention/page';

const puts: unknown[] = [];
let saved = { audio_done_retention_h: 0, audio_orphan_retention_h: 48, result_retention_days: 30, can_edit: true };

beforeEach(() => {
  puts.length = 0;
  saved = { audio_done_retention_h: 0, audio_orphan_retention_h: 48, result_retention_days: 30, can_edit: true };
  vi.stubGlobal('fetch', async (_url: string, init: RequestInit = {}) => {
    if (init.method === 'PUT') {
      const body = JSON.parse(String(init.body)) as Partial<typeof saved>;
      puts.push(body);
      saved = { ...saved, ...body };
    }
    return Response.json(saved);
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

function open() {
  render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <RetentionPage />
    </SWRConfig>,
  );
}

describe('Conservation', () => {
  it('garde l’audio après la transcription, le temps choisi', async () => {
    open();
    const input = await screen.findByLabelText('Audio d’une vidéo transcrite');
    expect(input).toHaveValue(0);
    fireEvent.change(input, { target: { value: '72' } });
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }));

    expect(await screen.findByRole('status')).toHaveTextContent('Enregistré');
    expect(puts).toEqual([{ audio_done_retention_h: 72, audio_orphan_retention_h: 48, result_retention_days: 30 }]);
    expect(input).toHaveValue(72);
  });

  it('demande confirmation avant de supprimer des textes plus tôt', async () => {
    open();
    fireEvent.change(await screen.findByLabelText('Texte d’une vidéo'), { target: { value: '7' } });
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }));
    expect(screen.getByRole('alert')).toHaveTextContent('plus de 7 jours');
    expect(puts).toEqual([]);

    fireEvent.click(screen.getByRole('button', { name: 'Confirmer' }));

    expect(await screen.findByRole('status')).toHaveTextContent('Enregistré');
    expect(puts).toHaveLength(1);
  });

  it.each(['', '-1', '1.5', '0'])('refuse « %s » pour un audio en échec', async (value) => {
    open();
    fireEvent.change(await screen.findByLabelText('Audio d’une vidéo en échec ou en pause'), { target: { value } });

    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled();
  });

  it('montre les durées sans les laisser changer à qui n’est pas administrateur', async () => {
    saved = { ...saved, can_edit: false };
    open();

    expect(await screen.findByLabelText('Texte d’une vidéo')).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument();
  });
});
