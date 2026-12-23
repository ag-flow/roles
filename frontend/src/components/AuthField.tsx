import type { InputHTMLAttributes } from 'react';

type Props = InputHTMLAttributes<HTMLInputElement> & { label: string; name: string };

/** Champ obligatoire des formulaires d'authentification. */
export function AuthField({ label, ...input }: Props) {
  return (
    <label style={{ display: 'block', marginBottom: '0.75rem', fontSize: '0.9rem' }}>
      <span style={{ display: 'block', marginBottom: '0.25rem' }}>{label}</span>
      <input
        required
        {...input}
        style={{
          width: '100%',
          padding: '0.5rem',
          border: '1px solid #d1d5db',
          borderRadius: 4,
          fontSize: '1rem',
          boxSizing: 'border-box',
        }}
      />
    </label>
  );
}
