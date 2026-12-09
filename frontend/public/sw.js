const BASE = new URL(self.registration.scope).pathname
const PREFIX = `dropkeep:${BASE}:`
const CACHE = `${PREFIX}shell-__BUILD_ID__`
const at = (path = '') => `${BASE}${path.replace(/^\/+/, '')}`
// Icon URLs carry ?v= (ICON_VERSION in src/lib/paths.ts) so a logo change is never served from an old cache.
const SHELL = ['', 'manifest.webmanifest?v=2', 'favicon.svg?v=2', 'logo.svg?v=2', 'icons/icon-192.png?v=2', 'icons/icon-512.png?v=2', 'icons/icon-maskable-512.png?v=2'].map(at)

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE)
    // cache: 'reload' skips the browser's HTTP cache, which may still hold the old logo.
    await cache.addAll(SHELL.map((path) => new Request(path, { cache: 'reload' })))
    const response = await fetch(at())
    if (response.ok) {
      await cache.put(at(), response.clone())
      const html = await response.text()
      const assets = [...html.matchAll(/(?:src|href)="([^"]+)"/g)].map((match) => new URL(match[1], self.registration.scope)).filter((url) => url.origin === self.location.origin && url.pathname.startsWith(at('assets/'))).map((url) => url.href)
      if (assets.length) await cache.addAll([...new Set(assets)])
    }
    try {
      const response = await fetch(at('.vite/manifest.json'))
      if (response.ok && response.headers.get('content-type')?.includes('json')) {
        const manifest = await response.json()
        const files = Object.values(manifest).flatMap((entry) => [entry.file, ...(entry.css || []), ...(entry.assets || [])]).filter(Boolean).map(at)
        if (files.length) await cache.addAll([...new Set(files)])
      }
    } catch { /* Development has no production manifest. */ }
    await self.skipWaiting()
  })())
})

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((key) => (key.startsWith(PREFIX) && key !== CACHE) || (BASE === '/' && key.startsWith('dropkeep-shell-'))).map((key) => caches.delete(key)))).then(() => self.clients.claim()))
})

self.addEventListener('fetch', (event) => {
  const request = event.request
  const url = new URL(request.url)
  if (request.method !== 'GET' || url.origin !== self.location.origin || !url.pathname.startsWith(BASE) || url.pathname.startsWith(at('api/'))) return
  if (request.mode === 'navigate') {
    // Only cache the app entry document; a 404 or another page must not replace it.
    event.respondWith(fetch(request).catch(() => caches.match(at())))
    return
  }
  if (!url.pathname.startsWith(at('assets/')) && !SHELL.includes(url.pathname + url.search) && url.pathname !== at('.vite/manifest.json')) return
  event.respondWith(caches.match(request).then((cached) => cached || fetch(request)))
})

function safeTarget(path) {
  const url = new URL(path || at('notifications'), self.location.origin)
  return url.origin === self.location.origin && url.pathname.startsWith(BASE) ? url.href : new URL(at('notifications'), self.location.origin).href
}

self.addEventListener('push', (event) => {
  event.waitUntil((async () => {
    let payload = {}
    try { payload = event.data?.json() || {} } catch { /* Always display a notification. */ }
    await self.registration.showNotification(payload.title || 'Dropkeep alert', {
      body: payload.body || 'A saved watch has a new match.',
      icon: at('icons/icon-192.png?v=2'), badge: at('icons/badge-96.png'),
      tag: payload.tag || 'dropkeep-alert',
      data: { url: safeTarget(payload.url) },
    })
  })())
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const target = safeTarget(event.notification.data?.url)
  event.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(async (clients) => {
    const existing = clients.find((client) => client.url.startsWith(self.registration.scope))
    if (existing) {
      await existing.navigate(target)
      return existing.focus()
    }
    return self.clients.openWindow(target)
  }))
})
