'use client';

import { useRef, useState } from 'react';

interface Props {
  loaded: boolean;
  /** Contenu du fichier en base64, forme attendue par le stockage des secrets. */
  onLoaded: (base64: string) => void;
  onError: (message: string) => void;
}

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error);
    // « data:<type>;base64,<contenu> » : seul le contenu nous intéresse.
    reader.onload = () => resolve(String(reader.result).split(',')[1] ?? '');
    reader.readAsDataURL(file);
  });
}

/** Zone où déposer (ou choisir) un fichier cookies.txt. */
export function CookiesFileInput({ loaded, onLoaded, onError }: Props) {
  const [fileName, setFileName] = useState('');
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const handleFile = async (file: File | undefined) => {
    if (!file) return;
    try {
      const base64 = await fileToBase64(file);
      setFileName(file.name);
      onLoaded(base64);
    } catch (e) {
      onError('Erreur de lecture du fichier : ' + String(e));
    }
  };

  return (
    <div
      onClick={() => inputRef.current?.click()}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        void handleFile(e.dataTransfer.files[0]);
      }}
      style={{
        border: `2px dashed ${dragging ? '#2563eb' : loaded ? '#16a34a' : '#d1d5db'}`,
        borderRadius: 6,
        padding: '1.25rem',
        textAlign: 'center',
        cursor: 'pointer',
        backgroundColor: dragging ? '#eff6ff' : loaded ? '#f0fdf4' : '#fafafa',
        userSelect: 'none',
        fontSize: '0.875rem',
      }}
    >
      <input
        ref={inputRef}
        type="file"
        aria-label="Fichier cookies.txt"
        accept=".txt,text/plain"
        onChange={(e) => void handleFile(e.target.files?.[0])}
        style={{ display: 'none' }}
      />
      {loaded ? (
        <span data-loaded style={{ color: '#16a34a', fontWeight: 500 }}>
          ✓ {fileName}
        </span>
      ) : (
        <span style={{ color: '#6b7280' }}>
          {dragging
            ? 'Relâche pour charger'
            : 'Glisse ton fichier cookies.txt ici ou clique pour parcourir'}
        </span>
      )}
    </div>
  );
}
