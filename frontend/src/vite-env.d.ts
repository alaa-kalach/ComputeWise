/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** "false" = talk to the real backend; anything else (or unset) = mocks, no backend needed. */
  readonly VITE_USE_MOCKS?: string;
  readonly VITE_API_URL?: string;
  readonly VITE_SUPABASE_URL?: string;
  readonly VITE_SUPABASE_PUBLISHABLE_KEY?: string;
  /** Minutes without activity before an automatic sign-out; unset = 30, 0 = never. */
  readonly VITE_IDLE_MINUTES?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
