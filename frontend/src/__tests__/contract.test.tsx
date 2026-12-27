import { readFileSync } from 'node:fs';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ApiKeysPage from '@/app/my-stack/api-keys/page';
import ContractPage from '@/app/my-stack/api-keys/contract/page';

// Le vrai contrat et le vrai Swagger UI : un contrat qu'il ne sait pas lire doit se voir ici.
const CONTRACT = JSON.parse(readFileSync('../docs/contracts/roles-mcp.openapi.json', 'utf-8'));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function open(page: JSX.Element, answer: () => Response) {
  const fetched = vi.fn(async () => answer());
  vi.stubGlobal('fetch', fetched);
  render(<SWRConfig value={{ provider: () => new Map() }}>{page}</SWRConfig>);
  return fetched;
}

describe('Contrat de l’API', () => {
  it('est accessible depuis les clés d’API', () => {
    open(<ApiKeysPage />, () => Response.json([]));

    expect(screen.getByRole('link', { name: /Consulter le contrat/ })).toHaveAttribute(
      'href',
      '/my-stack/api-keys/contract',
    );
  });

  it('montre les routes et le rappel, sans permettre d’essai', async () => {
    const fetched = open(<ContractPage />, () => Response.json(CONTRACT));

    await waitFor(() => expect(document.querySelector('#operations-Travaux-submitJob')).not.toBeNull(), {
      timeout: 15000,
    });
    expect(document.body.textContent).toContain('Webhooks');
    fireEvent.click(document.querySelector('#operations-Travaux-submitJob .opblock-summary-control')!);
    await waitFor(() => expect(document.querySelector('#operations-Travaux-submitJob .opblock-body')).not.toBeNull());
    expect(document.querySelector('.try-out')).toBeNull();
    expect(document.querySelector('.authorize')).toBeNull();
    expect(fetched).toHaveBeenCalledTimes(1);
  }, 20000);

  it('se télécharge sous le nom de sa version', async () => {
    open(<ContractPage />, () => Response.json(CONTRACT));
    let name = '';
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => undefined }));
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function click(this: HTMLAnchorElement) {
      name = this.download;
    });
    fireEvent.click(await screen.findByRole('button', { name: /Télécharger/ }));

    expect(name).toBe(`roles-${CONTRACT.info.version}.openapi.json`);
  });

  it('dit pourquoi il ne s’affiche pas', async () => {
    open(<ContractPage />, () => Response.json({ detail: 'session expirée' }, { status: 401 }));

    expect(await screen.findByRole('alert')).toHaveTextContent('session expirée');
  });
});
