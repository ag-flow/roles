import { api } from './client';

export interface Contract {
  openapi: string;
  info: { title: string; version: string };
}

export async function getContract(): Promise<Contract> {
  return api<Contract>('/api/contract');
}
