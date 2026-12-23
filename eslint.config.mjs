// Flat ESLint config for the Node workspace (apps/web and packages/*).
// eslint-config-next includes React, React Hooks, jsx-a11y and @next/next rules.
import nextCoreWebVitals from 'eslint-config-next/core-web-vitals';
import nextTypescript from 'eslint-config-next/typescript';

const config = [
  {
    ignores: [
      '**/node_modules/**',
      '**/.next/**',
      '**/coverage/**',
      '**/playwright-report/**',
      '**/test-results/**',
      '**/schema.gen.ts',
      '**/next-env.d.ts',
      'apps/api/**',
      'docs/**',
    ],
  },
  ...nextCoreWebVitals,
  ...nextTypescript,
  {
    settings: { next: { rootDir: 'apps/web' } },
  },
];

export default config;
