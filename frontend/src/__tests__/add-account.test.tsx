import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AddAccountModal } from '@/app/my-stack/social-accounts/AddAccountModal';

const COOKIES = '.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tabc';
const calls: { method: string; url: string; body: unknown }[] = [];
let credentialStatus = 201;

beforeEach(() => {
  calls.length = 0;
  credentialStatus = 201;
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET';
    calls.push({ method, url, body: init.body ? JSON.parse(String(init.body)) : undefined });
    if (method === 'DELETE') return new Response(null, { status: 204 });
    if (url === '/api/secrets') return Response.json({ id: 'sec-1' }, { status: 201 });
    return Response.json(
      credentialStatus === 201 ? { id: 'cred-1' } : { detail: 'missing required cookies' },
      { status: credentialStatus },
    );
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

async function addFile(onSaved = vi.fn()) {
  render(
    <AddAccountModal platform="youtube" onClose={vi.fn()} onSaved={onSaved} />,
  );
  const file = new File([COOKIES], 'cookies.txt', { type: 'text/plain' });
  fireEvent.change(screen.getByLabelText('Fichier cookies.txt'), {
    target: { files: [file] },
  });
  await screen.findByText(/cookies\.txt/, { selector: 'span[data-loaded]' });
  fireEvent.click(screen.getByRole('button', { name: 'Ajouter' }));
  return onSaved;
}

describe('AddAccountModal', () => {
  it('crée le compte depuis le fichier déposé, sans passer par les secrets', async () => {
    const onSaved = await addFile();

    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const posts = calls.filter((c) => c.method === 'POST');
    expect(posts[0]).toMatchObject({
      url: '/api/secrets',
      body: { secret_type: 'youtube-cookies', value: btoa(COOKIES) },
    });
    expect(posts[1]).toMatchObject({ url: '/api/credentials', body: { secret_id: 'sec-1' } });
  });

  it('ne garde pas un fichier refusé et montre la raison', async () => {
    credentialStatus = 400;
    const onSaved = await addFile();

    expect(await screen.findByText(/missing required cookies/)).toBeInTheDocument();
    expect(calls.at(-1)).toMatchObject({ method: 'DELETE', url: '/api/secrets/sec-1' });
    expect(onSaved).not.toHaveBeenCalled();
  });
});
