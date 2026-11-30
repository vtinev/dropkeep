export const APP_BASE = import.meta.env.BASE_URL.replace(/\/$/, '')

export function appUrl(path = '/') {
  if (APP_BASE && (path === APP_BASE || path.startsWith(`${APP_BASE}/`))) return path
  return `${APP_BASE}/${path.replace(/^\/+/, '')}`
}

export function routePath(path: string) {
  if (APP_BASE && (path === APP_BASE || path.startsWith(`${APP_BASE}/`)))
    return path.slice(APP_BASE.length) || '/'
  return path
}
