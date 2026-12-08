import { defineConfig } from "vite";

// SPEC-0015 P-10: la página de firma es otro build. La sirve solo el broker, desde `dist-firma`, con
// la CSP de P-11 (`script-src 'self'`, `style-src 'self'`, `img-src 'self'`): nada en línea.
// - `modulePreload.polyfill: false`: sin el polyfill no hay ningún script en línea.
// - `assetsInlineLimit: 0`: nada como `data:`; todo es un archivo de `assets/`.
// - Sin React: `firma.html` y `src/firma/principal.ts`, que escribe con `textContent`.
export default defineConfig({
  build: {
    outDir: "dist-firma",
    emptyOutDir: true,
    modulePreload: { polyfill: false },
    assetsInlineLimit: 0,
    rolldownOptions: { input: "firma.html" },
  },
});
