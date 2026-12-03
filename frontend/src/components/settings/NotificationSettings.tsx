import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { BellRing, Download } from 'lucide-react'
import { Button, Input, useToast } from '@/components/ui'
import { api } from '@/lib/api'
import {
  backgroundPushEnabled,
  backgroundPushSupported,
  enableBackgroundPush,
  disableBackgroundPush,
  browserNotificationsEnabled,
  browserNotificationsSupported,
  canInstallPwa,
  disableBrowserNotifications,
  enableBrowserNotifications,
  installPwa,
  showBrowserNotification,
} from '@/lib/pwa'
import type { SettingsFormProps } from './settingsForm'

/** Browser alerts, app installation, digest time, quiet hours and the default drop. */
export function NotificationSettings({ form, update }: SettingsFormProps) {
  const toast = useToast()
  const [browserAlerts, setBrowserAlerts] = useState(browserNotificationsEnabled)
  const [backgroundAlerts, setBackgroundAlerts] = useState(backgroundPushEnabled)
  const [pushBusy, setPushBusy] = useState(false)
  const [installable, setInstallable] = useState(canInstallPwa)
  const pushConfig = useQuery({ queryKey: ['push-config'], queryFn: api.pushConfig })
  useEffect(() => {
    const updateAlerts = () => {
      setBackgroundAlerts(backgroundPushEnabled())
      setBrowserAlerts(browserNotificationsEnabled())
    }
    window.addEventListener('pricewatch:notification-setting', updateAlerts)
    const updateInstall = () => setInstallable(canInstallPwa())
    window.addEventListener('pricewatch:installable', updateInstall)
    return () => {
      window.removeEventListener('pricewatch:installable', updateInstall)
      window.removeEventListener('pricewatch:notification-setting', updateAlerts)
    }
  }, [])
  return (
    <section className="surface p-5">
      <h2 className="mb-1 flex items-center gap-2 font-semibold">
        <BellRing size={17} /> Notifications & app
      </h2>
      <p className="mb-4 text-sm muted">
        Install PriceWatch and receive native alerts for new watch events while the app is connected.
      </p>
      <div className="space-y-3">
        <div className="flex items-center justify-between gap-3">
          <div>
            <p className="text-sm font-medium">Browser notifications</p>
            <p className="text-xs faint">
              Permission: {browserNotificationsSupported() ? Notification.permission : 'unsupported'}
            </p>
          </div>
          <Button
            onClick={async () => {
              if (browserAlerts) {
                disableBrowserNotifications()
                setBrowserAlerts(false)
                return
              }
              const enabled = await enableBrowserNotifications()
              setBrowserAlerts(enabled)
              toast(
                enabled ? 'Browser notifications enabled' : 'Notification permission was not granted',
                enabled ? 'ok' : 'error',
              )
            }}
            disabled={!browserNotificationsSupported()}
          >
            {browserAlerts ? 'Disable' : 'Enable'}
          </Button>
        </div>
        {browserAlerts && (
          <Button
            className="w-full"
            variant="ghost"
            onClick={() =>
              showBrowserNotification(
                'PriceWatch is ready',
                'Browser notifications are working.',
                '/settings',
              )
            }
          >
            Send test notification
          </Button>
        )}
        <div className="flex items-center justify-between gap-3 border-t border-[var(--border)] pt-3">
          <div>
            <p className="text-sm font-medium">Background browser alerts</p>
            <p className="text-xs faint">
              Arrive even after this tab closes.{' '}
              {pushConfig.data?.enabled ? 'Server ready.' : 'Requires the Web Push server add-on.'}
            </p>
          </div>
          <Button
            loading={pushBusy}
            disabled={!backgroundPushSupported() || (!backgroundAlerts && !pushConfig.data?.enabled)}
            onClick={async () => {
              setPushBusy(true)
              try {
                if (backgroundAlerts) {
                  await disableBackgroundPush()
                  setBackgroundAlerts(false)
                } else {
                  await enableBackgroundPush()
                  setBackgroundAlerts(true)
                }
                toast(backgroundAlerts ? 'Background alerts disabled' : 'Background alerts enabled')
              } catch (error) {
                toast(error instanceof Error ? error.message : 'Could not update background alerts', 'error')
              } finally {
                setPushBusy(false)
              }
            }}
          >
            {backgroundAlerts ? 'Disable background' : 'Enable background'}
          </Button>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border)] pt-3">
          <div>
            <p className="text-sm font-medium">Install PriceWatch</p>
            <p className="text-xs faint">Standalone window, offline shell, and quick actions.</p>
          </div>
          <Button
            disabled={!installable}
            onClick={async () => {
              const installed = await installPwa()
              setInstallable(canInstallPwa())
              if (installed) toast('PriceWatch installed')
            }}
          >
            <Download size={14} /> {installable ? 'Install' : 'Installed / unavailable'}
          </Button>
        </div>
        <div className="grid grid-cols-2 gap-3 border-t border-[var(--border)] pt-3">
          <label className="space-y-1">
            <span className="text-xs faint">Digest hour</span>
            <Input
              type="number"
              min="0"
              max="23"
              value={form.digestHour}
              onChange={(event) => update({ digestHour: event.target.value })}
            />
          </label>
          <label className="space-y-1">
            <span className="text-xs faint">Digest minute</span>
            <Input
              type="number"
              min="0"
              max="59"
              value={form.digestMinute}
              onChange={(event) => update({ digestMinute: event.target.value })}
            />
          </label>
          <label className="space-y-1">
            <span className="text-xs faint">Quiet hours start</span>
            <Input
              type="number"
              min="0"
              max="23"
              value={form.quietStart}
              onChange={(event) => update({ quietStart: event.target.value })}
            />
          </label>
          <label className="space-y-1">
            <span className="text-xs faint">Quiet hours end</span>
            <Input
              type="number"
              min="0"
              max="23"
              value={form.quietEnd}
              onChange={(event) => update({ quietEnd: event.target.value })}
            />
          </label>
          <label className="col-span-2 space-y-1">
            <span className="text-xs faint">Default drop threshold (%)</span>
            <Input
              type="number"
              min="0"
              max="100"
              step="0.5"
              value={form.dropThreshold}
              onChange={(event) => update({ dropThreshold: event.target.value })}
            />
          </label>
        </div>
      </div>
    </section>
  )
}
