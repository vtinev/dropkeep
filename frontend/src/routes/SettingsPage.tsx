import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BellRing, Bot, Cpu, Database, Download, KeyRound, RefreshCw } from 'lucide-react'
import { PageHeader } from '@/components/Layout'
import { Badge, Button, ErrorNote, Input, Select, Skeleton, Toggle, useToast } from '@/components/ui'
import { downloadFile } from '@/lib/download'
import { api, getToken, setToken, usesHubSession } from '@/lib/api'
import { backgroundPushEnabled, backgroundPushSupported, enableBackgroundPush, disableBackgroundPush, browserNotificationsEnabled, browserNotificationsSupported, canInstallPwa, disableBrowserNotifications, enableBrowserNotifications, installPwa, showBrowserNotification } from '@/lib/pwa'

export function SettingsPage() {
  const client = useQueryClient()
  const toast = useToast()
  const [apiToken, setApiToken] = useState(getToken)
  const [digestHour, setDigestHour] = useState('8')
  const [digestMinute, setDigestMinute] = useState('30')
  const [quietStart, setQuietStart] = useState('22')
  const [quietEnd, setQuietEnd] = useState('8')
  const [dropThreshold, setDropThreshold] = useState('5')
  const [llmEnabled, setLlmEnabled] = useState(true)
  const [llmProvider, setLlmProvider] = useState<'ollama' | 'lm_studio'>('ollama')
  const [lmStudioUrl, setLmStudioUrl] = useState('http://127.0.0.1:1234')
  const [llmModel, setLlmModel] = useState('qwen3:8b')
  const [embedModel, setEmbedModel] = useState('bge-m3')
  const [telegramToken, setTelegramToken] = useState('')
  const [pairing, setPairing] = useState<{ instructions: string; deep_link: string | null } | null>(null)
  const [browserAlerts, setBrowserAlerts] = useState(browserNotificationsEnabled)
  const [backgroundAlerts, setBackgroundAlerts] = useState(backgroundPushEnabled)
  const [pushBusy, setPushBusy] = useState(false)
  const [transferBusy, setTransferBusy] = useState(false)
  const [transferError, setTransferError] = useState('')
  const pushConfig = useQuery({ queryKey: ['push-config'], queryFn: api.pushConfig })
  const [installable, setInstallable] = useState(canInstallPwa)
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const telegram = useQuery({ queryKey: ['telegram'], queryFn: api.telegramStatus })
  const llm = useQuery({ queryKey: ['llm'], queryFn: api.llmStatus })
  useEffect(() => {
    const updateAlerts = () => { setBackgroundAlerts(backgroundPushEnabled()); setBrowserAlerts(browserNotificationsEnabled()) }
    window.addEventListener('pricewatch:notification-setting', updateAlerts)
    const updateInstall = () => setInstallable(canInstallPwa())
    window.addEventListener('pricewatch:installable', updateInstall)
    return () => { window.removeEventListener('pricewatch:installable', updateInstall); window.removeEventListener('pricewatch:notification-setting', updateAlerts) }
  }, [])
  useEffect(() => {
    if (!settings.data) return
    setDigestHour(String(settings.data.digest_hour ?? 8))
    setDigestMinute(String(settings.data.digest_minute ?? 30))
    setQuietStart(String(settings.data.quiet_hours_start ?? 22))
    setQuietEnd(String(settings.data.quiet_hours_end ?? 8))
    setDropThreshold(String(settings.data.default_drop_threshold_pct ?? 5))
    setLlmEnabled(Boolean(settings.data.llm_enabled))
    setLlmProvider(settings.data.llm_provider === 'lm_studio' ? 'lm_studio' : 'ollama')
    setLmStudioUrl(String(settings.data.lm_studio_url ?? 'http://127.0.0.1:1234'))
    setLlmModel(String(settings.data.llm_model ?? 'qwen3:8b'))
    setEmbedModel(String(settings.data.embed_model ?? 'bge-m3'))
  }, [settings.data])
  const save = useMutation({
    mutationFn: () => api.updateSettings({ digest_hour: Number(digestHour), digest_minute: Number(digestMinute), quiet_hours_start: Number(quietStart), quiet_hours_end: Number(quietEnd), default_drop_threshold_pct: Number(dropThreshold), llm_enabled: llmEnabled, llm_provider: llmProvider, lm_studio_url: lmStudioUrl, llm_model: llmModel, embed_model: embedModel }),
    onSuccess: () => { client.invalidateQueries({ queryKey: ['settings'] }); client.invalidateQueries({ queryKey: ['llm'] }); toast('Settings saved') },
  })
  const configureTelegram = useMutation({
    mutationFn: () => api.telegramConfigure(telegramToken),
    onSuccess: (data) => {
      setTelegramToken('')
      setPairing(null)
      client.invalidateQueries({ queryKey: ['telegram'] })
      toast(`Connected to @${data.bot_username ?? 'Telegram bot'}`)
    },
    onError: (error) => toast(error instanceof Error ? error.message : 'Could not save Telegram token'),
  })
  const pair = useMutation({ mutationFn: api.telegramPair, onSuccess: (data) => setPairing(data), onError: (error) => toast(error instanceof Error ? error.message : 'Could not create pairing code') })
  const testTelegram = useMutation({
    mutationFn: api.telegramTest,
    onSuccess: (data) => toast(data.sent ? 'Test message sent' : 'Telegram is not paired yet'),
  })
  const backup = useMutation({ mutationFn: api.backup, onSuccess: (data) => toast(data.backup ? 'Database backup created' : 'Backups are only available with SQLite'), onError: (error) => toast(error.message, 'error') })
  const reindex = useMutation({ mutationFn: api.reindex, onSuccess: (data) => toast(`Reindexed ${data.updated} records`), onError: (error) => toast(error.message, 'error') })
  const housekeeping = useMutation({ mutationFn: api.housekeeping, onSuccess: () => toast('Housekeeping completed'), onError: (error) => toast(error.message, 'error') })

  if (settings.isPending) return <Skeleton className="h-72" />
  if (settings.error) {
    return (
      <>
        <PageHeader title="Could not load settings" description="Check your connection and try again." />
        <div className="max-w-xl space-y-4">
          {!usesHubSession && <TokenCard apiToken={apiToken} setApiToken={setApiToken} />}
          <ErrorNote error={settings.error} />
          <Button onClick={() => { void settings.refetch() }}>Try again</Button>
        </div>
      </>
    )
  }
  return (
    <>
      <PageHeader title="Settings" description="Authentication, alerts, and local intelligence." />
      <div className="grid gap-5 xl:grid-cols-2">
        {!usesHubSession && <TokenCard apiToken={apiToken} setApiToken={setApiToken} />}
        <section className="surface p-5">
          <div className="mb-1 flex items-center justify-between"><h2 className="flex items-center gap-2 font-semibold"><Bot size={17} /> Telegram</h2><Badge tone={telegram.data?.paired ? 'down' : telegram.data?.configured ? 'warn' : 'neutral'}>{telegram.data?.paired ? 'paired' : telegram.data?.configured ? 'token saved' : 'not configured'}</Badge></div>
          <p className="mb-4 text-sm muted">Create a bot with @BotFather, paste its token here, then pair your private chat.</p>
          <label className="mb-3 block space-y-1.5"><span className="text-sm font-medium">Bot token</span><div className="flex gap-2"><Input type="password" value={telegramToken} onChange={(event) => setTelegramToken(event.target.value)} placeholder={telegram.data?.configured ? 'Token stored — paste to replace' : '123456789:AA…'} /><Button loading={configureTelegram.isPending} disabled={!telegramToken.trim()} onClick={() => configureTelegram.mutate()}>Save token</Button></div></label>
          {telegram.data?.bot_username && <p className="mb-3 text-xs faint">Bot: @{telegram.data.bot_username}</p>}
          {pairing ? <div className="rounded-lg bg-[var(--bg-subtle)] p-3 text-sm"><code>{pairing.instructions}</code>{pairing.deep_link && <Button className="mt-3 w-full" variant="primary" onClick={() => window.open(pairing.deep_link!, '_blank', 'noopener,noreferrer')}>Open bot and pair</Button>}</div> : <div className="flex gap-2"><Button loading={pair.isPending} disabled={!telegram.data?.configured || telegram.data?.paired} onClick={() => pair.mutate()}>{telegram.data?.paired ? 'Paired' : 'Create pairing code'}</Button>{telegram.data?.paired && <Button loading={testTelegram.isPending} onClick={() => testTelegram.mutate()}>Send test</Button>}</div>}
        </section>
        <section className="surface p-5 xl:col-span-2">
          <div className="mb-4 flex items-center justify-between"><h2 className="flex items-center gap-2 font-semibold"><Cpu size={17} /> Local LLM</h2><Badge tone={llm.data?.available ? 'down' : 'warn'}>{llm.data?.available ? `${llm.data.provider} online` : 'fallback mode'}</Badge></div>
          <div className="grid gap-4 md:grid-cols-2">
            <label className="space-y-1.5"><span className="text-sm font-medium">Provider</span><Select value={llmProvider} onChange={(event) => setLlmProvider(event.target.value as 'ollama' | 'lm_studio')}><option value="ollama">Ollama</option><option value="lm_studio">LM Studio</option></Select></label>
            <div className="flex items-end justify-between rounded-lg border border-[var(--border)] px-3 py-2"><div><p className="text-sm font-medium">Enable enrichment</p><p className="text-xs faint">Matching and extraction degrade safely when offline.</p></div><Toggle checked={llmEnabled} onChange={setLlmEnabled} label="Enable local LLM" /></div>
            {llmProvider === 'lm_studio' && <label className="space-y-1.5 md:col-span-2"><span className="text-sm font-medium">LM Studio server URL</span><Input value={lmStudioUrl} onChange={(event) => setLmStudioUrl(event.target.value)} placeholder="http://127.0.0.1:1234" /></label>}
            <label className="space-y-1.5"><span className="text-sm font-medium">Chat model identifier</span><Input value={llmModel} onChange={(event) => setLlmModel(event.target.value)} /></label>
            <label className="space-y-1.5"><span className="text-sm font-medium">Embedding model identifier</span><Input value={embedModel} onChange={(event) => setEmbedModel(event.target.value)} /></label>
          </div>
          {llmProvider === 'lm_studio' && <div className="mt-4 rounded-lg bg-[var(--bg-subtle)] p-3 text-sm muted"><strong className="text-[var(--text)]">Recommended:</strong> Qwen3-8B GGUF Q4_K_M for an 8 GB GPU, or Qwen3-14B GGUF Q4_K_M with at least 12 GB VRAM; use Nomic Embed Text v1.5 for embeddings. Load both in LM Studio, start the Developer server, then copy their identifiers into the fields above.</div>}
          {llm.data?.installed_models?.length ? <p className="mt-3 text-xs faint">Server models: {llm.data.installed_models.join(', ')}</p> : null}
        </section>
        <section className="surface p-5">
          <h2 className="mb-1 flex items-center gap-2 font-semibold"><BellRing size={17} /> Notifications & app</h2>
          <p className="mb-4 text-sm muted">Install PriceWatch and receive native alerts for new watch events while the app is connected.</p>
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-3"><div><p className="text-sm font-medium">Browser notifications</p><p className="text-xs faint">Permission: {browserNotificationsSupported() ? Notification.permission : 'unsupported'}</p></div><Button onClick={async () => {
              if (browserAlerts) { disableBrowserNotifications(); setBrowserAlerts(false); return }
              const enabled = await enableBrowserNotifications(); setBrowserAlerts(enabled); toast(enabled ? 'Browser notifications enabled' : 'Notification permission was not granted', enabled ? 'ok' : 'error')
            }} disabled={!browserNotificationsSupported()}>{browserAlerts ? 'Disable' : 'Enable'}</Button></div>
            {browserAlerts && <Button className="w-full" variant="ghost" onClick={() => showBrowserNotification('PriceWatch is ready', 'Browser notifications are working.', '/settings')}>Send test notification</Button>}
            <div className="flex items-center justify-between gap-3 border-t border-[var(--border)] pt-3"><div><p className="text-sm font-medium">Background browser alerts</p><p className="text-xs faint">Arrive even after this tab closes. {pushConfig.data?.enabled ? 'Server ready.' : 'Requires the Web Push server add-on.'}</p></div><Button loading={pushBusy} disabled={!backgroundPushSupported() || (!backgroundAlerts && !pushConfig.data?.enabled)} onClick={async () => {
              setPushBusy(true)
              try {
                if (backgroundAlerts) { await disableBackgroundPush(); setBackgroundAlerts(false) }
                else { await enableBackgroundPush(); setBackgroundAlerts(true) }
                toast(backgroundAlerts ? 'Background alerts disabled' : 'Background alerts enabled')
              } catch (error) { toast(error instanceof Error ? error.message : 'Could not update background alerts', 'error') }
              finally { setPushBusy(false) }
            }}>{backgroundAlerts ? 'Disable background' : 'Enable background'}</Button></div>
            <div className="flex items-center justify-between gap-3 border-t border-[var(--border)] pt-3"><div><p className="text-sm font-medium">Install PriceWatch</p><p className="text-xs faint">Standalone window, offline shell, and quick actions.</p></div><Button disabled={!installable} onClick={async () => { const installed = await installPwa(); setInstallable(canInstallPwa()); if (installed) toast('PriceWatch installed') }}><Download size={14} /> {installable ? 'Install' : 'Installed / unavailable'}</Button></div>
            <div className="grid grid-cols-2 gap-3 border-t border-[var(--border)] pt-3">
              <label className="space-y-1"><span className="text-xs faint">Digest hour</span><Input type="number" min="0" max="23" value={digestHour} onChange={(event) => setDigestHour(event.target.value)} /></label>
              <label className="space-y-1"><span className="text-xs faint">Digest minute</span><Input type="number" min="0" max="59" value={digestMinute} onChange={(event) => setDigestMinute(event.target.value)} /></label>
              <label className="space-y-1"><span className="text-xs faint">Quiet hours start</span><Input type="number" min="0" max="23" value={quietStart} onChange={(event) => setQuietStart(event.target.value)} /></label>
              <label className="space-y-1"><span className="text-xs faint">Quiet hours end</span><Input type="number" min="0" max="23" value={quietEnd} onChange={(event) => setQuietEnd(event.target.value)} /></label>
              <label className="col-span-2 space-y-1"><span className="text-xs faint">Default drop threshold (%)</span><Input type="number" min="0" max="100" step="0.5" value={dropThreshold} onChange={(event) => setDropThreshold(event.target.value)} /></label>
            </div>
          </div>
        </section>
        <section className="surface p-5">
          <h2 className="mb-1 flex items-center gap-2 font-semibold"><Database size={17} /> Maintenance</h2>
          <p className="mb-4 text-sm muted">Create a consistent backup, refresh AI matching data, or run cleanup now.</p>
          <div className="grid gap-2 sm:grid-cols-3"><Button loading={backup.isPending} onClick={() => backup.mutate()}><Download size={14} /> Backup</Button><Button loading={reindex.isPending} onClick={() => reindex.mutate()}><RefreshCw size={14} /> Reindex</Button><Button loading={housekeeping.isPending} onClick={() => housekeeping.mutate()}>Clean up</Button></div>
        </section>
        <section className="surface p-5 xl:col-span-2">
          <h2 className="font-semibold">Move watches & preferences</h2>
          <p className="mt-1 text-sm muted">Export a JSON configuration or add watches from another installation. Credentials and price history stay out of the export. Product links refresh on their next scheduled check.</p>
          {transferError && <p role="alert" className="mt-3 text-sm text-[var(--color-up)]">{transferError}</p>}
          <div className="mt-4 flex flex-wrap items-center gap-3"><Button loading={transferBusy} onClick={async () => {
            setTransferBusy(true); setTransferError('')
            try { const config = await api.exportConfiguration(); downloadFile(JSON.stringify({ ...config, browser: { theme: localStorage.getItem('pricewatch.theme') || 'system' } }, null, 2), 'pricewatch-config.json') }
            catch (error) { setTransferError(error instanceof Error ? error.message : 'Export failed') }
            finally { setTransferBusy(false) }
          }}>Export configuration</Button><label className="text-sm">Import configuration<input aria-label="Import configuration" className="ml-3 max-w-full text-xs" type="file" accept="application/json,.json" disabled={transferBusy} onChange={async (event) => {
            const file = event.target.files?.[0]
            event.target.value = ''
            if (!file) return
            setTransferBusy(true); setTransferError('')
            try {
              if (file.size > 2_000_000) throw new Error('Choose a configuration smaller than 2 MB.')
              const config = JSON.parse(await file.text())
              const result = await api.importConfiguration(config)
              if (['light', 'dark', 'system'].includes(config.browser?.theme)) { localStorage.setItem('pricewatch.theme', config.browser.theme); window.dispatchEvent(new Event('pricewatch:theme')) }
              await client.invalidateQueries()
              toast(`Imported ${result.created} watches; ${result.skipped} already present`)
            } catch (error) { setTransferError(error instanceof Error ? error.message : 'Import failed') }
            finally { setTransferBusy(false) }
          }} /></label></div>
        </section>
      </div>
      <div className="mt-5 flex justify-end"><Button variant="primary" loading={save.isPending} onClick={() => save.mutate()}>Save settings</Button></div>
    </>
  )
}

function TokenCard({ apiToken, setApiToken: changeToken }: { apiToken: string; setApiToken: (value: string) => void }) {
  return (
    <section className="surface p-5">
      <h2 className="mb-1 flex items-center gap-2 font-semibold"><KeyRound size={17} /> API access</h2>
      <p className="mb-4 text-sm muted">Stored only in this browser and sent as a bearer token.</p>
      <div className="flex gap-2">
        <Input type="password" value={apiToken} onChange={(event) => changeToken(event.target.value)} placeholder="Shared API token" />
        <Button onClick={() => { setToken(apiToken); location.reload() }} disabled={!apiToken.trim()}>Save</Button>
      </div>
    </section>
  )
}
