import { useEffect, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { PageHeader } from '@/components/Layout'
import { Button, ErrorNote, Skeleton, useToast } from '@/components/ui'
import { Gauge, KeyRound, ServerCog } from 'lucide-react'
import { ApiAccessSettings } from '@/components/settings/ApiAccessSettings'
import { EnvSettings, type EnvField } from '@/components/settings/EnvSettings'
import { LlmSettings } from '@/components/settings/LlmSettings'
import { MaintenanceSettings } from '@/components/settings/MaintenanceSettings'
import { NotificationSettings } from '@/components/settings/NotificationSettings'
import type { SettingsForm } from '@/components/settings/settingsForm'
import { TelegramSettings } from '@/components/settings/TelegramSettings'
import { TransferSettings } from '@/components/settings/TransferSettings'
import { api, getToken, usesProxyAuth } from '@/lib/api'
import { useRouter } from '@/lib/router'

// Shown until the stored settings load; matches the server defaults.
const DEFAULT_FORM: SettingsForm = {
  digestHour: '8',
  digestMinute: '30',
  quietStart: '22',
  quietEnd: '8',
  dropThreshold: '5',
  llmEnabled: true,
  llmProvider: 'ollama',
  lmStudioUrl: 'http://127.0.0.1:1234',
  llmModel: 'qwen3:8b',
  embedModel: 'bge-m3',
}

const STORE_FIELDS: EnvField[] = [
  {
    key: 'ebay_client_id',
    label: 'eBay App ID (client ID)',
    type: 'text',
    hint: 'From a free eBay developer account. With both keys, eBay searches use the official Browse API.',
  },
  { key: 'ebay_client_secret', label: 'eBay Cert ID (client secret)', type: 'secret' },
  {
    key: 'facebook_cookie',
    label: 'Facebook cookie',
    type: 'secret',
    multiline: true,
    placeholder: 'c_user=…; xs=…',
    hint: 'The Cookie header from your own logged-in browser. Facebook Marketplace stores need it.',
  },
  {
    key: 'facebook_cities',
    label: 'Facebook Marketplace cities',
    type: 'text',
    placeholder: 'sofia,plovdiv,varna,burgas',
    hint: 'Comma-separated location names searched when a search names no city.',
  },
]

const AI_FIELDS: EnvField[] = [
  { key: 'ollama_url', label: 'Ollama server URL', type: 'url', placeholder: 'http://127.0.0.1:11434' },
  {
    key: 'lm_studio_api_key',
    label: 'LM Studio API key',
    type: 'secret',
    hint: 'Only if your LM Studio server requires one.',
  },
  {
    key: 'llm_vision_model',
    label: 'Vision model',
    type: 'text',
    placeholder: 'qwen3-vl-8b',
    hint: 'Reads image-only brochures. Leave empty to keep brochures as links.',
  },
  {
    key: 'brochure_extract_max_pages',
    label: 'Brochure pages to read',
    type: 'number',
    min: 1,
    max: 200,
  },
  {
    key: 'brochure_extract_enabled',
    label: 'Read brochures with the vision model',
    type: 'toggle',
    hint: 'Turns brochure pages into searchable offers.',
  },
]

const SCRAPING_FIELDS: EnvField[] = [
  {
    key: 'default_rate_limit_rps',
    label: 'Requests per second, per site',
    type: 'number',
    min: 0.01,
    max: 5,
    step: 0.05,
    hint: 'The default for stores without their own limit. 0.2 is one request every 5 seconds.',
  },
  { key: 'http_timeout_seconds', label: 'Request timeout (seconds)', type: 'number', min: 5, max: 180 },
  { key: 'max_retries', label: 'Retries after a failed request', type: 'number', min: 0, max: 8 },
  {
    key: 'http_cache_ttl_seconds',
    label: 'Page cache (seconds)',
    type: 'number',
    min: 0,
    max: 86400,
    hint: 'How long a fetched page is reused. 0 turns the cache off.',
  },
  { key: 'user_agent', label: 'User agent', type: 'text' },
]

export function SettingsPage() {
  const client = useQueryClient()
  const toast = useToast()
  const { navigate } = useRouter()
  const [apiToken, setApiToken] = useState(getToken)
  const [form, setForm] = useState<SettingsForm>(DEFAULT_FORM)
  const update = (fields: Partial<SettingsForm>) => setForm((current) => ({ ...current, ...fields }))
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  useEffect(() => {
    if (!settings.data) return
    setForm({
      digestHour: String(settings.data.digest_hour ?? 8),
      digestMinute: String(settings.data.digest_minute ?? 30),
      quietStart: String(settings.data.quiet_hours_start ?? 22),
      quietEnd: String(settings.data.quiet_hours_end ?? 8),
      dropThreshold: String(settings.data.default_drop_threshold_pct ?? 5),
      llmEnabled: Boolean(settings.data.llm_enabled),
      llmProvider: settings.data.llm_provider === 'lm_studio' ? 'lm_studio' : 'ollama',
      lmStudioUrl: String(settings.data.lm_studio_url ?? 'http://127.0.0.1:1234'),
      llmModel: String(settings.data.llm_model ?? 'qwen3:8b'),
      embedModel: String(settings.data.embed_model ?? 'bge-m3'),
    })
  }, [settings.data])
  const save = useMutation({
    mutationFn: () =>
      api.updateSettings({
        digest_hour: Number(form.digestHour),
        digest_minute: Number(form.digestMinute),
        quiet_hours_start: Number(form.quietStart),
        quiet_hours_end: Number(form.quietEnd),
        default_drop_threshold_pct: Number(form.dropThreshold),
        llm_enabled: form.llmEnabled,
        llm_provider: form.llmProvider,
        lm_studio_url: form.lmStudioUrl,
        llm_model: form.llmModel,
        embed_model: form.embedModel,
      }),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ['settings'] })
      client.invalidateQueries({ queryKey: ['llm'] })
      toast('Settings saved')
    },
    onError: (error) => toast(error.message, 'error'),
  })

  if (settings.isPending) return <Skeleton className="h-72" />
  if (settings.error) {
    return (
      <>
        <PageHeader title="Could not load settings" description="Check your connection and try again." />
        <div className="max-w-xl space-y-4">
          {!usesProxyAuth && <ApiAccessSettings apiToken={apiToken} setApiToken={setApiToken} />}
          <ErrorNote error={settings.error} />
          <Button
            onClick={() => {
              void settings.refetch()
            }}
          >
            Try again
          </Button>
        </div>
      </>
    )
  }
  return (
    <>
      <PageHeader title="Settings" description="Authentication, alerts, and local intelligence." />
      <div className="space-y-6">
        <SettingsGroup title="Alerts and access">
          <TelegramSettings />
          <NotificationSettings form={form} update={update} />
          {!usesProxyAuth && <ApiAccessSettings apiToken={apiToken} setApiToken={setApiToken} />}
        </SettingsGroup>
        <SettingsGroup title="Local AI">
          <LlmSettings form={form} update={update} />
          <EnvSettings
            title="AI connections"
            icon={<ServerCog size={17} />}
            description="Model server addresses, keys and brochure reading."
            fields={AI_FIELDS}
            values={settings.data}
          />
        </SettingsGroup>
        <SettingsGroup title="Connections and limits">
          <EnvSettings
            title="Store keys"
            icon={<KeyRound size={17} />}
            description="Keys and cookies some stores need. Saved here, they replace the values from the .env file and apply at once. Saved secrets are never shown again."
            fields={STORE_FIELDS}
            values={settings.data}
          />
          <EnvSettings
            title="Scraping limits"
            icon={<Gauge size={17} />}
            description="How politely and patiently Dropkeep fetches pages."
            fields={SCRAPING_FIELDS}
            values={settings.data}
          />
        </SettingsGroup>
        <SettingsGroup title="Your data">
          <MaintenanceSettings />
          <TransferSettings />
        </SettingsGroup>
      </div>
      <div className="mt-5 flex flex-wrap justify-end gap-2">
        <Button onClick={() => navigate('/setup')}>Run setup again</Button>
        <Button variant="primary" loading={save.isPending} onClick={() => save.mutate()}>
          Save settings
        </Button>
      </div>
    </>
  )
}

function SettingsGroup({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title}>
      <h2 className="mb-2 text-sm font-medium muted">{title}</h2>
      <div className="surface divide-y divide-[var(--border)]">{children}</div>
    </section>
  )
}
