import animate from "tailwindcss-animate";
/** @type {import('tailwindcss').Config} */
export default {
  darkMode: ["class"],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    container: { center: true, padding: "1.5rem", screens: { "2xl": "1360px" } },
    extend: {
      fontFamily: {
        serif: ['"Fraunces Variable"', "Georgia", "serif"],
        sans: ['"Inter Variable"', "system-ui", "sans-serif"],
      },
      colors: {
        border: "hsl(var(--border))",
        input: "hsl(var(--input))",
        ring: "hsl(var(--ring))",
        background: "hsl(var(--background))",
        foreground: "hsl(var(--foreground))",
        primary: { DEFAULT: "hsl(var(--primary))", foreground: "hsl(var(--primary-foreground))" },
        secondary: { DEFAULT: "hsl(var(--secondary))", foreground: "hsl(var(--secondary-foreground))" },
        destructive: { DEFAULT: "hsl(var(--destructive))", foreground: "hsl(var(--destructive-foreground))" },
        muted: { DEFAULT: "hsl(var(--muted))", foreground: "hsl(var(--muted-foreground))" },
        accent: { DEFAULT: "hsl(var(--accent))", foreground: "hsl(var(--accent-foreground))" },
        card: { DEFAULT: "hsl(var(--card))", foreground: "hsl(var(--card-foreground))" },
        /* Light "paper" theme. The app was designed dark, so the palette is remapped here once:
           navy = paper tones, white = ink (so white/5 borders become soft ink lines), and the
           light accent shades become deep ones that read well on paper. */
        navy: { 950: "#fbf8f1", 900: "#f5efe3", 850: "#f1ead9", 800: "#ebe2cd", 700: "#6b5a43", 600: "#cfc0a0" },
        white: "#3b2f22",
        paper: "#ffffff",
        ink: "#2a2118",
        gold: "#b8892c",
        emerald: { 50: "#ecfdf5", 100: "#065f46", 200: "#047857", 300: "#047857", 400: "#0f8a63", 500: "#0b7a57", 600: "#065f46", 700: "#064e3b" },
        amber: { 100: "#92400e", 200: "#a35a0b", 300: "#b45309", 400: "#d97706", 500: "#b45309" },
        red: { 200: "#b91c1c", 300: "#b91c1c", 400: "#dc2626", 500: "#dc2626" },
        sky: { 200: "#0369a1", 300: "#0369a1", 400: "#0284c7" },
        teal: { 300: "#0f766e", 500: "#0d9488" },
      },
      borderRadius: { lg: "var(--radius)", md: "calc(var(--radius) - 2px)", sm: "calc(var(--radius) - 4px)" },
      keyframes: {
        shimmer: { "100%": { transform: "translateX(100%)" } },
      },
      animation: { shimmer: "shimmer 1.6s infinite" },
    },
  },
  plugins: [animate],
};
