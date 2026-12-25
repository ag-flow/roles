import type { CredentialPlatform, UserCredential } from './types';

export const PLATFORM_LABELS: Record<CredentialPlatform, string> = {
  youtube: 'YouTube',
  instagram: 'Instagram',
  tiktok: 'TikTok',
};

/** Du plus ancien au plus récent, à l'inverse de l'API : « Compte 1 » vient avant « Compte 2 ». */
export function oldestFirst(accounts: UserCredential[]): UserCredential[] {
  return [...accounts].sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at));
}

export const accountName = ({ label, number }: UserCredential) => label?.trim() || `Compte ${number}`;
