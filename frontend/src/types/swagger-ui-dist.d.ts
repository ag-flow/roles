// Seulement ce qui sert ici : les types publiés à part suivent une version bien plus ancienne.
declare module 'swagger-ui-dist/swagger-ui-es-bundle.js' {
  export default function SwaggerUIBundle(options: {
    domNode: HTMLElement;
    spec: object;
    supportedSubmitMethods: string[];
    validatorUrl: string | null;
    defaultModelsExpandDepth: number;
    docExpansion: 'list' | 'full' | 'none';
    plugins: (() => object)[];
  }): unknown;
}
