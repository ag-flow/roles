import { render, screen } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AddSecretModal } from '@/app/my-stack/secrets/AddSecretModal';

beforeEach(() => {
  vi.stubGlobal('fetch', async () => Response.json([]));
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('AddSecretModal', () => {
  it('ne propose que les services qui transcrivent, puis les cookies', async () => {
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <AddSecretModal onClose={vi.fn()} onSaved={vi.fn()} />
      </SWRConfig>,
    );

    const type = await screen.findByLabelText<HTMLSelectElement>('Type de secret');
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
});
