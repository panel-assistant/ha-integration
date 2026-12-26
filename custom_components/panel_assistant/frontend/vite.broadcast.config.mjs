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

// Likewise only its own pieces of the shared look: the file that picks them is run here and replaced by its results.
const ownLook = {
  name: 'broadcast-look',
  enforce: 'pre',
  async load(id) {
    if (!/\/src\/broadcast-look\.mjs$/.test(id)) return null;
    const look = await import(id);
    return Object.entries(look).filter(([, value]) => typeof value === 'string')
      .map(([name, value]) => `export const ${name} = ${JSON.stringify(value)};`).join('\n');
  },
};

export default defineConfig({
  publicDir: false,
  plugins: [ownTexts, ownLook],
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
