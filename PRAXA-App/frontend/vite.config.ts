import path from "node:path"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

// The API runs on FastAPI (uvicorn) during development; in production the same
// FastAPI process serves this bundle from dist/, so the app always talks to a
// same-origin "/api" and never needs CORS or a base-URL environment variable.
const API_TARGET = process.env.PRAXA_API_URL ?? "http://127.0.0.1:8000"

// React Compiler: memoises components and hooks at build time, so the code no
// longer has to say `useMemo` / `useCallback` everywhere to stay fast. React 19
// needs no runtime package for it. Components that break the Rules of React
// are skipped by the compiler rather than miscompiled, and the lint rules in
// eslint-plugin-react-hooks 7 report those same breaks - which is why CI runs
// eslint with --max-warnings=0.
export default defineConfig({
  plugins: [react({ babel: { plugins: ["babel-plugin-react-compiler"] } })],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: API_TARGET,
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: true,
  },
})
