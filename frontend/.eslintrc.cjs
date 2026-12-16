/* ESLint configuration for the Vite + React + TypeScript frontend. */
module.exports = {
  root: true,
  env: { browser: true, es2020: true },
  parser: '@typescript-eslint/parser',
  parserOptions: { ecmaVersion: 'latest', sourceType: 'module', ecmaFeatures: { jsx: true } },
  plugins: ['@typescript-eslint', 'react-hooks', 'react-refresh'],
  extends: ['eslint:recommended', 'plugin:@typescript-eslint/recommended', 'plugin:react-hooks/recommended'],
  ignorePatterns: ['dist', 'node_modules', 'coverage', '*.cjs'],
  rules: {
    'react-refresh/only-export-components': ['warn', { allowConstantExport: true }],
    // Blocking dialogs and stray logging were replaced by toasts; keep it that way.
    'no-alert': 'error',
    'no-console': ['warn', { allow: ['warn', 'error'] }],
    '@typescript-eslint/no-unused-vars': ['warn', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
  },
  overrides: [
    {
      files: ['src/**/*.test.{ts,tsx}', 'src/test/**'],
      rules: { '@typescript-eslint/no-explicit-any': 'off' },
    },
    {
      // shadcn/ui files export a component together with its variants helper (cva).
      files: ['src/components/ui/**'],
      rules: { 'react-refresh/only-export-components': 'off' },
    },
  ],
}
