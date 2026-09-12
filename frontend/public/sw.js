const CACHE = 'pricewatch-shell-v2'
const SHELL = ['/', '/manifest.webmanifest', '/favicon.svg', '/logo.svg', '/icons/icon-192.png', '/icons/icon-512.png', '/icons/icon-maskable-512.png']

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE)
    await cache.addAll(SHELL)
    // Vite fingerprints production bundles. Cache the entry points from HTML
    // and every lazy route listed in its production build manifest.
    const response = await fetch('/')
    if (response.ok) {
      await cache.put('/', response.clone())
      const html = await response.text()
      const assets = [...html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)].map((match) => match[1])
      if (assets.length) await cache.addAll([...new Set(assets)])
    }
    try {
      const manifestResponse = await fetch('/.vite/manifest.json')
      if (manifestResponse.ok) {
        const manifest = await manifestResponse.json()
        const files = Object.values(manifest).flatMap((entry) => [entry.file, ...(entry.css || []), ...(entry.assets || [])]).filter(Boolean).map((file) => `/${file}`)
        if (files.length) await cache.addAll([...new Set(files)])
      }
    } catch {
      // The development server has no build manifest; runtime caching covers it.
    }
    await self.skipWaiting()
  })())
})

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key)))).then(() => self.clients.claim()))
})

self.addEventListener('fetch', (event) => {
  const request = event.request
  const url = new URL(request.url)
  if (request.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return

  if (request.mode === 'navigate') {
    event.respondWith(fetch(request).then((response) => {
      const copy = response.clone()
      caches.open(CACHE).then((cache) => cache.put('/', copy))
      return response
    }).catch(() => caches.match('/')))
    return
  }

  event.respondWith(caches.match(request).then((cached) => {
    const fresh = fetch(request).then((response) => {
      if (response.ok) caches.open(CACHE).then((cache) => cache.put(request, response.clone()))
      return response
    }).catch(() => cached)
    return cached || fresh
  }))
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const target = new URL(event.notification.data?.url || '/watches', self.location.origin).href
  event.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
    const existing = clients.find((client) => new URL(client.url).origin === self.location.origin)
    if (existing) {
      existing.navigate(target)
      return existing.focus()
    }
    return self.clients.openWindow(target)
  }))
})
