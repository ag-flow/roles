'use client';

import { useEffect, useRef, useState } from 'react';
import 'swagger-ui-dist/swagger-ui.css';
import type { Contract } from '@/lib/api/contract';

const hidden = () => () => null;
/** Sans essai possible, demander une clé ne servirait à rien. */
const withoutAuthorize = () => ({ wrapComponents: { authorizeBtn: hidden, authorizeOperationBtn: hidden } });

/** Swagger UI, en lecture seule. */
export function ContractViewer({ contract }: { contract: Contract }) {
  const container = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    // À la demande : ce module pèse plus que le reste du site.
    import('swagger-ui-dist/swagger-ui-es-bundle.js')
      .then(({ default: SwaggerUIBundle }) => {
        if (cancelled || !container.current) return;
        SwaggerUIBundle({
          domNode: container.current,
          spec: contract,
          // Pas d'essai : il passerait avec la session de la personne, et une transcription se paie.
          supportedSubmitMethods: [],
          // Sinon le contrat est annoncé au validateur en ligne de swagger.io.
          validatorUrl: null,
          defaultModelsExpandDepth: 0,
          docExpansion: 'list',
          plugins: [withoutAuthorize],
        });
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [contract]);

  if (failed) {
    return (
      <p role="alert" style={{ color: '#b91c1c', fontSize: 14 }}>
        L’affichage n’a pas pu être chargé. Recharge la page, ou télécharge le contrat.
      </p>
    );
  }
  return <div ref={container} />;
}
