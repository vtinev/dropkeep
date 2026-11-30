import { readFileSync } from 'node:fs'
import vm from 'node:vm'
import { test } from 'node:test'
import assert from 'node:assert/strict'

function worker(base = '/tracker/') {
  const handlers = {}
  const deleted = []
  const notices = []
  const self = {
    registration: {
      scope: `https://example.com${base}`,
      showNotification: async (...args) => notices.push(args),
    },
    location: { origin: 'https://example.com' },
    clients: { claim: async () => {}, matchAll: async () => [], openWindow: async () => {} },
    addEventListener: (event, callback) => {
      handlers[event] = callback
    },
  }
  vm.runInNewContext(readFileSync(new URL('../public/sw.js', import.meta.url), 'utf8'), {
    self,
    URL,
    caches: {
      keys: async () => ['sibling-app', 'pricewatch:/other/:old', `pricewatch:${base}:old`],
      delete: async (key) => deleted.push(key),
    },
  })
  return { handlers, deleted, notices }
}

test('activation removes only caches belonging to this installation', async () => {
  const { handlers, deleted } = worker()
  let finished
  handlers.activate({
    waitUntil: (promise) => {
      finished = promise
    },
  })
  await finished
  assert.deepEqual(deleted, ['pricewatch:/tracker/:old'])
})

test('prefixed API calls and sibling applications bypass the cache', () => {
  const { handlers } = worker()
  for (const path of ['/tracker/api/v1/settings', '/sibling/assets/file.js', '/tracker/unknown.json']) {
    let intercepted = false
    handlers.fetch({
      request: { method: 'GET', url: `https://example.com${path}` },
      respondWith: () => {
        intercepted = true
      },
    })
    assert.equal(intercepted, false, path)
  }
})

test('push displays a scoped alert and rejects off-origin navigation', async () => {
  const { handlers, notices } = worker()
  let finished
  handlers.push({
    data: { json: () => ({ title: 'Price drop', body: 'Now €800', url: 'https://unrelated.example/path' }) },
    waitUntil: (promise) => {
      finished = promise
    },
  })
  await finished
  assert.equal(notices[0][0], 'Price drop')
  assert.equal(notices[0][1].icon, '/tracker/icons/icon-192.png')
  assert.equal(notices[0][1].data.url, 'https://example.com/tracker/notifications')
})
