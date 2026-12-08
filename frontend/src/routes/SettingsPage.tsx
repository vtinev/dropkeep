import { useEffect, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { PageHeader } from '@/components/Layout'
import { Button, ErrorNote, Skeleton, useToast } from '@/components/ui'
import { ApiAccessSettings } from '@/components/settings/ApiAccessSettings'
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
