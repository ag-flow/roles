/** Bouton d'envoi des formulaires d'authentification. */
export function AuthButton({ label, color = '#2563eb' }: { label: string; color?: string }) {
  return (
    <button
      type="submit"
      style={{
        padding: '0.75rem 1.5rem',
        fontSize: '1rem',
        backgroundColor: color,
        color: 'white',
        border: 'none',
        borderRadius: 6,
        cursor: 'pointer',
        width: '100%',
      }}
    >
      {label}
    </button>
  );
}
