import { render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BootstrapForm } from '@/components/BootstrapForm';
import { bootstrapMessage, createFirstAccount, getBootstrapState } from '@/lib/bootstrap';

const ACCOUNT = {
  username: 'gael',
  email: 'g@example.org',
  password: 'une phrase de passe',
  confirmation: 'une phrase de passe',
};
const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  vi.stubEnv('BACKEND_INTERNAL_URL', 'http://back:1');
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

const answer = (status: number, body: unknown = {}) =>
  fetchMock.mockResolvedValue(new Response(JSON.stringify(body), { status }));

describe('getBootstrapState', () => {
  it('distingue base vide, compte existant et service muet', async () => {
    answer(200, { required: true });
    expect(await getBootstrapState()).toBe('required');
    answer(200, { required: false });
    expect(await getBootstrapState()).toBe('done');
    answer(500);
    expect(await getBootstrapState()).toBe('unavailable');
    fetchMock.mockRejectedValue(new TypeError('réseau'));
    expect(await getBootstrapState()).toBe('unavailable');
  });
});

describe('createFirstAccount', () => {
  it('envoie le compte sans la confirmation', async () => {
    answer(201);
    expect(await createFirstAccount(ACCOUNT)).toBeNull();
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('http://back:1/api/auth/bootstrap');
    expect(JSON.parse(String(init.body))).toEqual({
      username: 'gael',
      email: 'g@example.org',
      password: 'une phrase de passe',
    });
  });

  it('refuse deux mots de passe différents sans appeler le service', async () => {
    expect(await createFirstAccount({ ...ACCOUNT, confirmation: 'autre' })).toBe('mismatch');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('traduit chaque refus', async () => {
    for (const [status, reason] of [
      [409, 'exists'],
      [422, 'invalid'],
      [500, 'unavailable'],
    ] as const) {
      answer(status);
      expect(await createFirstAccount(ACCOUNT)).toBe(reason);
    }
  });
});

describe('bootstrapMessage', () => {
  it('explique une connexion refusée', () => {
    expect(bootstrapMessage('refused')).toMatch(/^Connexion refusée/);
  });

  it('ignore un code inconnu venu de l’URL', () => {
    expect(bootstrapMessage('exists')).toContain('existe déjà');
    expect(bootstrapMessage('<b>x</b>')).toBeNull();
    expect(bootstrapMessage('toString')).toBeNull();
    expect(bootstrapMessage(undefined)).toBeNull();
  });
});

describe('BootstrapForm', () => {
  it('demande identifiant, email et mot de passe confirmé', () => {
    render(<BootstrapForm action={vi.fn()} />);
    expect(screen.getByLabelText('Identifiant')).toBeRequired();
    expect(screen.getByLabelText('Email')).toHaveAttribute('type', 'email');
    expect(screen.getByLabelText(/^Mot de passe/)).toHaveAttribute('minlength', '12');
    expect(screen.getByLabelText('Confirmer le mot de passe')).toBeRequired();
  });
});
