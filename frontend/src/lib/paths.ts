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

/**
 * Bump when the logo or app icons change. The files keep their names, so a browser that cached
 * the old ones can keep showing them for days; a new query string makes it fetch them again.
 * Keep it in step with index.html, public/manifest.webmanifest and public/sw.js.
 */
export const ICON_VERSION = '2'
export const LOGO_URL = `${import.meta.env.BASE_URL}logo.svg?v=${ICON_VERSION}`
