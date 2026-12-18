/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Public backend URL for static hosting (e.g. Vercel). Empty = same origin. */
  readonly VITE_API_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
