import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AddSecretModal } from '@/app/my-stack/secrets/AddSecretModal';

let sent: unknown[] = [];
let answerWallets: () => Promise<Response>;

beforeEach(() => {
  sent = [];
  answerWallets = async () => Response.json([]);
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    if (url === '/api/wallets') return answerWallets();
    sent.push(JSON.parse(String(init.body)));
    return Response.json({ id: 's' }, { status: 201 });
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

function open() {
  render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <AddSecretModal onClose={vi.fn()} onSaved={vi.fn()} />
    </SWRConfig>,
  );
  fireEvent.change(screen.getByLabelText('Libellé'), { target: { value: 'Ma clé' } });
  fireEvent.change(screen.getByLabelText('Clé API'), { target: { value: 'k' } });
  return screen.getByRole('button', { name: 'Ajouter' });
}

describe('AddSecretModal', () => {
  it('ne propose que les services qui transcrivent, puis les cookies', () => {
    open();

    const type = screen.getByLabelText<HTMLSelectElement>('Type de secret');
    expect([...type.options].map((o) => o.value)).toEqual([
      'assemblyai',
      'deepgram',
      'openai-whisper',
      'youtube-cookies',
      'instagram-cookies',
      'tiktok-cookies',
    ]);
    expect(type.value).toBe('assemblyai');
  });

  it('attend de connaître les coffres, puis range la clé dans le premier', async () => {
    let reply = (_: Response) => {};
    answerWallets = () => new Promise((resolve) => (reply = resolve));
    const add = open();

    expect(add).toBeDisabled();
    expect(screen.getByLabelText('Stockage')).toHaveDisplayValue('Chargement des coffres…');

    reply(Response.json([{ id: 'w1', label: 'Mon coffre' }]));
    await waitFor(() => expect(add).toBeEnabled());
    fireEvent.click(add);
    await waitFor(() => expect(sent).toMatchObject([{ wallet_id: 'w1' }]));
  });

  it('range la clé dans la base quand il n’y a aucun coffre', async () => {
    const add = open();

    await waitFor(() => expect(add).toBeEnabled());
    fireEvent.click(add);
    await waitFor(() => expect(sent).toMatchObject([{ wallet_id: null }]));
  });

  it('n’enregistre rien tant que les coffres sont illisibles', async () => {
    answerWallets = async () => Response.json({}, { status: 500 });
    const add = open();

    expect(await screen.findByText(/Impossible de lire tes coffres/)).toBeInTheDocument();
    expect(add).toBeDisabled();
  });
});
