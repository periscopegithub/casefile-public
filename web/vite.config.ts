import tailwindcss from '@tailwindcss/vite';
import type { Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import { configDefaults, defineConfig } from 'vitest/config';

const release: { readonly releaseGuard: Plugin; readonly isolatedOutDir: string } =
  await import(new URL('./scripts/build-vite.mjs', import.meta.url).href);

export default defineConfig({
  plugins: [react(), tailwindcss(), release.releaseGuard],
  build: { outDir: release.isolatedOutDir, rollupOptions: {output: {manualChunks(id) {
      if (id.includes("commonjsHelpers") || id.includes("/tslib/")) return "shared-runtime";
  }}} },
  server: { proxy: { '/api': 'http://127.0.0.1:8077' } },
  test: {
    include: ['src/**/*.test.{ts,tsx}', 'scripts/assistant-card-browser.test.mjs',
      'scripts/assistant-card-contract.test.mjs', 'scripts/assistant-card-timeout.test.mjs',
      'scripts/assistant-cards-drift.test.mjs', 'scripts/assistant-cards.test.mjs',
      'scripts/assistant-test-screenshots.test.mjs', 'scripts/build-verification.test.mjs'],
    exclude: [...configDefaults.exclude, 'scripts/preproduction*', 'scripts/recovery*', 'scripts/release*',
      'scripts/build-release.test.mjs', 'scripts/graph-review/**'],
  },
});
