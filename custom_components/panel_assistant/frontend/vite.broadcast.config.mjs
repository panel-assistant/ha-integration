import { defineConfig } from 'vite';
import { fileURLToPath } from 'node:url';

// Every dashboard loads this file, so it carries only its own texts from each language's catalogue.
const ownTexts = {
  name: 'broadcast-texts',
  enforce: 'pre',
  transform(code, id) {
    if (/\/src\/translations\/[^/]+\.json$/.test(id)) return { code: JSON.stringify({ broadcast: JSON.parse(code).broadcast }), map: null };
  },
};

export default defineConfig({
  publicDir: false,
  plugins: [ownTexts],
  build: {
    target: 'es2022',
    outDir: '../static',
    emptyOutDir: false,
    sourcemap: false,
    lib: {
      entry: fileURLToPath(new URL('./src/broadcast-card.mjs', import.meta.url)),
      formats: ['es'],
      fileName: () => 'broadcast-card.js',
    },
    rolldownOptions: { output: { codeSplitting: false } },
  },
});
