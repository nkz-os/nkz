/** @type {import('tailwindcss').Config} */
// Only for the browser tests: in a module these classes come from the host's own stylesheet.
export default {
  presets: [require('@nekazari/design-tokens/tailwind')],
  darkMode: 'class',
  content: ['./src/**/*.{ts,tsx}', './tests/**/*.tsx'],
  plugins: [],
};
