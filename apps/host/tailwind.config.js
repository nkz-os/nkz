/** @type {import('tailwindcss').Config} */
export default {
  presets: [
    require('@nekazari/design-tokens/tailwind'),
  ],
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
    // Scan workspace packages so Tailwind doesn't purge their classes
    "../../packages/viewer-kit/src/**/*.{js,ts,jsx,tsx}",
    "../../packages/ui-kit/src/**/*.{js,ts,jsx,tsx}",
  ],
  darkMode: 'class', // Enable class-based dark mode
  theme: {
    extend: {
      fontFamily: {
        // The typeface is chosen in src/fonts/fonts.css.
        sans: ['var(--nkz-font-sans)', 'system-ui', 'sans-serif'],
        display: ['var(--nkz-font-display)', 'system-ui', 'sans-serif'],
        mono: ['var(--nkz-font-mono)', 'ui-monospace', 'monospace'],
      },
      // Smooth transitions for theme switching
      transitionDuration: {
        DEFAULT: '200ms',
      },
      transitionTimingFunction: {
        DEFAULT: 'cubic-bezier(0.4, 0, 0.2, 1)',
      },
      // Enhanced animation utilities
      keyframes: {
        'fade-in': {
          '0%': { opacity: '0' },
          '100%': { opacity: '1' },
        },
        'fade-out': {
          '0%': { opacity: '1' },
          '100%': { opacity: '0' },
        },
        'slide-in-right': {
          '0%': { transform: 'translateX(100%)' },
          '100%': { transform: 'translateX(0)' },
        },
        'slide-in-left': {
          '0%': { transform: 'translateX(-100%)' },
          '100%': { transform: 'translateX(0)' },
        },
        'slide-up': {
          '0%': { transform: 'translateY(100%)' },
          '100%': { transform: 'translateY(0)' },
        },
        'slide-down': {
          '0%': { transform: 'translateY(-100%)' },
          '100%': { transform: 'translateY(0)' },
        },
        'scale-in': {
          '0%': { transform: 'scale(0.95)', opacity: '0' },
          '100%': { transform: 'scale(1)', opacity: '1' },
        },
        'pulse-slow': {
          '0%, 100%': { opacity: '1' },
          '50%': { opacity: '0.7' },
        },
      },
      animation: {
        'fade-in': 'fade-in 200ms ease-out',
        'fade-out': 'fade-out 200ms ease-in',
        'slide-in-right': 'slide-in-right 300ms ease-out',
        'slide-in-left': 'slide-in-left 300ms ease-out',
        'slide-up': 'slide-up 300ms ease-out',
        'slide-down': 'slide-down 300ms ease-out',
        'scale-in': 'scale-in 200ms ease-out',
        'pulse-slow': 'pulse-slow 2s cubic-bezier(0.4, 0, 0.6, 1) infinite',
      },
    },
  },
  // Federated modules are built from their own repos and loaded at runtime, so
  // their sources can never be in `content` above. Tailwind therefore purges
  // every design-token class the host does not itself happen to use, and a
  // module using a perfectly valid nkz token renders with no style and no
  // error. Emitting the whole token vocabulary is what makes the design system
  // usable across the module ecosystem.
  //
  // module-guaranteed-classes.json is a temporary bridge: palette classes that
  // modules still use and that only exist because the host used them too. It
  // keeps them generated while the host moves to tokens. The list may only
  // shrink (check_host_color_classes.py); delete the file once it is empty.
  safelist: [{ pattern: /-nkz-/ }, ...require('./module-guaranteed-classes.json')],
  plugins: [],
}
