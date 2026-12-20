import globals from 'globals';

export default [
  {
    files: ['src/**/*.{js,mjs}', 'tests/**/*.{js,mjs}'],
    rules: {
      'no-undef': 'error',
    },
  },
  {
    files: ['src/**/*.{js,mjs}'],
    languageOptions: {
      globals: globals.browser,
    },
  },
  {
    files: ['tests/**/*.{js,mjs}'],
    languageOptions: {
      globals: {
        ...globals.nodeBuiltin,
        // The Node test harnesses install these DOM stand-ins on globalThis.
        document: 'readonly',
        HTMLElement: 'readonly',
        window: 'readonly',
      },
    },
  },
  {
    files: ['tests/browser/**/*.{js,mjs}'],
    languageOptions: {
      globals: globals.browser,
    },
  },
];
