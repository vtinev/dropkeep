import { api } from '@/lib/api'
import type { Notification as PriceWatchNotification } from '@/lib/api'
import { appUrl } from '@/lib/paths'
import { money } from '@/lib/format'

const ENABLED_KEY = 'pricewatch.browser-notifications'
const LAST_NOTIFICATION_KEY = 'pricewatch.last-browser-notification'

type InstallPromptEvent = Event & {
  prompt: () => Promise<void>
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>
}

let installPrompt: InstallPromptEvent | null = null

export function registerPwa() {
  if ('serviceWorker' in navigator) {
    const register = () =>
      navigator.serviceWorker.register(appUrl('/sw.js'), { scope: appUrl('/') }).catch(() => undefined)
    if (document.readyState === 'complete') void register()
    else window.addEventListener('load', register, { once: true })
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
export const browserNotificationsEnabled = () =>
  browserNotificationsSupported() &&
  localStorage.getItem(ENABLED_KEY) === 'true' &&
  Notification.permission === 'granted'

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
    icon: appUrl('/icons/icon-192.png'),
    badge: appUrl('/icons/badge-96.png'),
    tag: `pricewatch-${Date.now()}`,
    data: { url: appUrl(url) },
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
  const unseen = notifications
    .filter((notification) => notification.id > latestSeen)
    .sort((a, b) => a.id - b.id)
  for (const notification of unseen.slice(-5)) {
    const payload = notification.payload
    const title = String(
      payload.title ?? payload.product_title ?? payload.listing_title ?? 'PriceWatch alert',
    )
    const price = payload.price_eur != null ? ` · ${money(Number(payload.price_eur))}` : ''
    const body = `${notification.event.replaceAll('_', ' ')}${price}`
    const url = typeof payload.app_url === 'string' ? payload.app_url : '/watches'
    await showBrowserNotification(title, body, url)
  }
  localStorage.setItem(LAST_NOTIFICATION_KEY, String(newestId))
}

const PUSH_KEY = 'pricewatch.background-push'
export const backgroundPushEnabled = () =>
  browserNotificationsSupported() && localStorage.getItem(PUSH_KEY) === 'true'
export const backgroundPushSupported = () =>
  browserNotificationsSupported() && 'PushManager' in window && window.isSecureContext

export async function enableBackgroundPush() {
  if (!backgroundPushSupported())
    throw new Error('Background alerts require a supported browser on HTTPS or localhost.')
  if ((await Notification.requestPermission()) !== 'granted')
    throw new Error('Allow notifications to enable background alerts.')
  const config = await api.pushConfig()
  if (!config.enabled || !config.public_key)
    throw new Error(config.reason || 'Background alerts are not configured.')
  const key = config.public_key.replaceAll('-', '+').replaceAll('_', '/')
  const bytes = Uint8Array.from(atob(key + '='.repeat((4 - (key.length % 4)) % 4)), (character) =>
    character.charCodeAt(0),
  )
  const registration = await navigator.serviceWorker.ready
  let existing = await registration.pushManager.getSubscription()
  if (
    existing?.options.applicationServerKey &&
    Array.from(new Uint8Array(existing.options.applicationServerKey)).join(',') !==
      Array.from(bytes).join(',')
  ) {
    await existing.unsubscribe()
    existing = null
  }
  const subscription =
    existing ||
    (await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes }))
  await api.subscribePush(subscription.toJSON())
  localStorage.setItem(ENABLED_KEY, 'true')
  localStorage.setItem(PUSH_KEY, 'true')
  window.dispatchEvent(new Event('pricewatch:notification-setting'))
}

export async function disableBackgroundPush() {
  const registration = await navigator.serviceWorker.getRegistration(appUrl('/'))
  const subscription = await registration?.pushManager.getSubscription()
  if (subscription) {
    await api.unsubscribePush(subscription.endpoint)
    await subscription.unsubscribe()
  }
  localStorage.removeItem(PUSH_KEY)
  window.dispatchEvent(new Event('pricewatch:notification-setting'))
}

export async function reconcileBackgroundPush() {
  if (!backgroundPushEnabled()) return
  const registration = await navigator.serviceWorker.getRegistration(appUrl('/'))
  const subscription = await registration?.pushManager.getSubscription()
  if (subscription && (await api.pushSubscriptionStatus(subscription.endpoint)).active) return
  localStorage.removeItem(PUSH_KEY)
  window.dispatchEvent(new Event('pricewatch:notification-setting'))
}
