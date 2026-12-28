/// <reference types="vitest/config" />
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Spec 51 §Web client serving (ADR-0009): the simulation server serves the
// production build. `GET /` returns dist/index.html; assets load from `/ui/`.
// The API routes the optional dev server forwards to the simulation server.
const API_ROUTES = ['/snapshot', '/events', '/history', '/control', '/command', '/actions', '/config', '/health']
const API_TARGET = 'http://localhost:8000'

export default defineConfig({
  base: '/ui/',
  plugins: [react(), tailwindcss()],
  build: { outDir: 'dist', emptyOutDir: true },
  server: {
    // Optional while editing the UI; play does not need it (ADR-0009 decision 5).
    proxy: Object.fromEntries(API_ROUTES.map((route) => [route, { target: API_TARGET, changeOrigin: false }])),
  },
  test: {
    environment: 'jsdom',
    globals: false,
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    restoreMocks: true,
  },
})
