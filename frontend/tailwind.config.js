/** @type {import('tailwindcss').Config} */
const colors = require("tailwindcss/colors");

// Text/background shades are CSS variables (styles.css) so light/dark switch without per-component dark: variants.
const v = (name) => `rgb(var(--${name}) / <alpha-value>)`;
const themed = (base, family, shades) =>
  Object.fromEntries(Object.entries(base).map(([k, val]) => [k, shades.includes(Number(k)) ? v(`${family}-${k}`) : val]));

module.exports = {
  content: ["./src/**/*.{html,ts}"],
  darkMode: "class",
  theme: {
    extend: {
      fontFamily: { mono: ["ui-monospace", "SFMono-Regular", "Menlo", "monospace"] },
      colors: {
        ink: { 950: v("ink-950"), 900: v("ink-900"), 850: v("ink-850"), 800: v("ink-800"), 700: v("ink-700"), 600: v("ink-600") },
        brand: themed(colors.teal, "brand", [200, 300, 400]),
        slate: themed(colors.slate, "slate", [100, 200, 300, 400, 500, 600]),
        rose: themed(colors.rose, "rose", [200, 300, 400]),
        amber: themed(colors.amber, "amber", [200, 300]),
        emerald: themed(colors.emerald, "emerald", [300]),
        sky: themed(colors.sky, "sky", [300]),
        violet: themed(colors.violet, "violet", [300]),
      },
      boxShadow: { soft: "0 1px 2px rgb(15 23 42 / 0.04), 0 4px 16px -4px rgb(15 23 42 / 0.08)" },
    },
  },
  plugins: [],
};
