import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'node:path'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { createHash } from 'node:crypto'

export default defineConfig({
  // Set when a reverse proxy serves the app under a path.
  base: process.env.VITE_BASE_PATH ? `${process.env.VITE_BASE_PATH}/` : '/',
  plugins: [
    react(),
    tailwindcss(),
    {
      name: 'version-service-worker',
      generateBundle(_options, bundle) {
        const publicDir = path.resolve(import.meta.dirname, 'public')
        const source = readFileSync(path.join(publicDir, 'sw.js'), 'utf8')
        // The worker caches files from public/ (logo, icons, manifest) cache-first, so their
        // contents must change the version too, or a new logo never reaches installed clients.
        const hash = createHash('sha256').update(source + Object.keys(bundle).sort().join('|'))
        for (const file of readdirSync(publicDir, { recursive: true, encoding: 'utf8' }).sort()) {
          const full = path.join(publicDir, file)
          if (file !== 'sw.js' && statSync(full).isFile()) hash.update(file).update(readFileSync(full))
        }
        const version = hash.digest('hex').slice(0, 12)
        this.emitFile({ type: 'asset', fileName: 'sw.js', source: source.replace('__BUILD_ID__', version) })
      },
    },
  ],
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
