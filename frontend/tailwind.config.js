/** @type {import('tailwindcss').Config} */
const colors = require("tailwindcss/colors");

// Design system shared with KodiDesk: Outfit, brand #465fff, gray scale, 8/12/16 radii.
// Surface/text shades are CSS variables (styles.css) so light/dark switch without per-component dark: variants.
const v = (name) => `rgb(var(--${name}) / <alpha-value>)`;
const themed = (base, family, shades) =>
  Object.fromEntries(Object.entries(base).map(([k, val]) => [k, shades.includes(Number(k)) ? v(`${family}-${k}`) : val]));

module.exports = {
  content: ["./src/**/*.{html,ts}"],
  darkMode: "class",
  theme: {
    extend: {
      fontFamily: {
        sans: ["Outfit", "-apple-system", "BlinkMacSystemFont", "Segoe UI", "sans-serif"],
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
      },
      colors: {
        ink: { 950: v("ink-950"), 900: v("ink-900"), 850: v("ink-850"), 800: v("ink-800"), 700: v("ink-700"), 600: v("ink-600") },
        brand: {
          25: v("brand-25"), 50: v("brand-50"), 100: v("brand-100"), 200: v("brand-200"), 300: v("brand-300"), 400: v("brand-400"),
          500: "#465fff", 600: "#3641f5", 700: "#2a31d8", 800: "#252dae", 900: "#262e89", 950: "#161950",
        },
        slate: themed(colors.slate, "slate", [100, 200, 300, 400, 500, 600]),
        rose: themed(colors.rose, "rose", [200, 300, 400]),
        amber: themed(colors.amber, "amber", [200, 300]),
        emerald: themed(colors.emerald, "emerald", [300]),
        sky: themed(colors.sky, "sky", [300]),
        violet: themed(colors.violet, "violet", [300]),
      },
      borderRadius: { lg: "8px", xl: "12px", "2xl": "16px" },
      boxShadow: {
        xs: "0 1px 2px rgba(16, 24, 40, 0.05)",
        soft: "0 1px 3px rgba(16, 24, 40, 0.1), 0 1px 2px rgba(16, 24, 40, 0.06)",
        pop: "0 12px 16px -4px rgba(16, 24, 40, 0.08), 0 4px 6px -2px rgba(16, 24, 40, 0.03)",
      },
    },
  },
  plugins: [],
};
