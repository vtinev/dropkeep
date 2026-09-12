import type { Notification as PriceWatchNotification } from '@/lib/api'

const ENABLED_KEY = 'pricewatch.browser-notifications'
const LAST_NOTIFICATION_KEY = 'pricewatch.last-browser-notification'

type InstallPromptEvent = Event & {
  prompt: () => Promise<void>
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>
}

let installPrompt: InstallPromptEvent | null = null

export function registerPwa() {
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => undefined))
  }
  window.addEventListener('beforeinstallprompt', (event) => {
    event.preventDefault()
    installPrompt = event as InstallPromptEvent
    window.dispatchEvent(new Event('pricewatch:installable'))
  })
  window.addEventListener('appinstalled', () => {
    installPrompt = null
    window.dispatchEvent(new Event('pricewatch:installable'))
  })
}

export const canInstallPwa = () => Boolean(installPrompt)

export async function installPwa(): Promise<boolean> {
  if (!installPrompt) return false
  await installPrompt.prompt()
  const choice = await installPrompt.userChoice
  if (choice.outcome === 'accepted') installPrompt = null
  return choice.outcome === 'accepted'
}

export const browserNotificationsSupported = () => 'Notification' in window && 'serviceWorker' in navigator
export const browserNotificationsEnabled = () => localStorage.getItem(ENABLED_KEY) === 'true' && Notification.permission === 'granted'

export async function enableBrowserNotifications(): Promise<boolean> {
  if (!browserNotificationsSupported()) return false
  const permission = await Notification.requestPermission()
  const enabled = permission === 'granted'
  localStorage.setItem(ENABLED_KEY, String(enabled))
  window.dispatchEvent(new Event('pricewatch:notification-setting'))
  return enabled
}

export function disableBrowserNotifications() {
  localStorage.setItem(ENABLED_KEY, 'false')
  window.dispatchEvent(new Event('pricewatch:notification-setting'))
}

export async function showBrowserNotification(title: string, body: string, url = '/watches') {
  if (!browserNotificationsEnabled()) return
  const registration = await navigator.serviceWorker.ready
  await registration.showNotification(title, {
    body,
    icon: '/icons/icon-192.png',
    badge: '/icons/badge-96.png',
    tag: `pricewatch-${Date.now()}`,
    data: { url },
  })
}

export async function deliverNewNotifications(notifications: PriceWatchNotification[]) {
  if (!browserNotificationsEnabled() || !notifications.length) return
  const latestSeen = Number(localStorage.getItem(LAST_NOTIFICATION_KEY) || 0)
  const newestId = Math.max(...notifications.map((notification) => notification.id))
  if (!latestSeen) {
    localStorage.setItem(LAST_NOTIFICATION_KEY, String(newestId))
    return
  }
  const unseen = notifications.filter((notification) => notification.id > latestSeen).sort((a, b) => a.id - b.id)
  for (const notification of unseen.slice(-5)) {
    const payload = notification.payload
    const title = String(payload.title ?? payload.product_title ?? payload.listing_title ?? 'PriceWatch alert')
    const price = payload.price_eur != null ? ` · €${Number(payload.price_eur).toFixed(2)}` : ''
    const body = `${notification.event.replaceAll('_', ' ')}${price}`
    const url = typeof payload.app_url === 'string' ? payload.app_url : '/watches'
    await showBrowserNotification(title, body, url)
  }
  localStorage.setItem(LAST_NOTIFICATION_KEY, String(newestId))
}
