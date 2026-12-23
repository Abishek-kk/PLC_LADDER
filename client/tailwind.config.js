/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#FFFFFF',
        panel: '#F8F9FA',
        ink: '#202124',
        muted: '#6B7280',
        line: '#E5E7EB',
        primary: { DEFAULT: '#2563EB', 50: '#EFF6FF', 100: '#DBEAFE', 600: '#2563EB', 700: '#1D4ED8' },
        ok: '#16A34A',
        warn: '#D97706',
        err: '#DC2626',
      },
      fontFamily: {
        sans: ['Inter', 'ui-sans-serif', 'system-ui', 'Segoe UI', 'Arial', 'sans-serif'],
        mono: ['ui-monospace', 'Cascadia Mono', 'Consolas', 'Menlo', 'monospace'],
      },
      boxShadow: { card: '0 1px 2px rgba(16,24,40,0.05)', pop: '0 8px 24px rgba(16,24,40,0.12)' },
    },
  },
  plugins: [],
};
