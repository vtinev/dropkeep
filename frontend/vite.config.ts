import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'node:path'
import { readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'

export default defineConfig({
  // Set when the app is served under a path — the Tin AI Hub relays it at
  // /modules/pricewatch/app. Unset, it builds for the origin root as before.
  base: process.env.VITE_BASE_PATH ? `${process.env.VITE_BASE_PATH}/` : '/',
  plugins: [react(), tailwindcss(), {
    name: 'version-service-worker',
    generateBundle(_options, bundle) {
      const source = readFileSync(path.resolve(import.meta.dirname, 'public/sw.js'), 'utf8')
      const version = createHash('sha256').update(source + Object.keys(bundle).sort().join('|')).digest('hex').slice(0, 12)
      this.emitFile({ type: 'asset', fileName: 'sw.js', source: source.replace('__BUILD_ID__', version) })
    },
  }],
  resolve: {
    alias: { '@': path.resolve(import.meta.dirname, './src') },
  },
  server: {
    port: 5173,
    proxy: {
      // Dev server talks to the API directly, so the built SPA and the dev SPA
      // use the exact same relative URLs.
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
    },
  },
  build: { outDir: 'dist', sourcemap: false, manifest: true, chunkSizeWarningLimit: 1200 },
})
