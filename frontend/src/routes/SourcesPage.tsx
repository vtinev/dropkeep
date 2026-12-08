import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Play, Radio, RefreshCw } from 'lucide-react'
import { SourcePacks } from '@/components/SourcePacks'
import { SourceSettingsPanel } from '@/components/SourceSettingsPanel'
import { RegionalSettings } from '@/components/RegionalSettings'
import { PageHeader } from '@/components/Layout'
import {
  Badge,
  Button,
  EmptyState,
  ErrorNote,
  Input,
  Select,
  Skeleton,
  Toggle,
  useToast,
} from '@/components/ui'
import { api } from '@/lib/api'
import type { SourceHealth } from '@/lib/api'
import { ago, cn } from '@/lib/format'

export function SourcesPage() {
  const client = useQueryClient()
  const toast = useToast()
  const sources = useQuery({
    queryKey: ['sources-health'],
    queryFn: api.sourcesHealth,
    refetchInterval: 30_000,
  })
  const refresh = () => client.invalidateQueries({ queryKey: ['sources-health'] })
  const update = useMutation({
    mutationFn: ({ id, body }: { id: number; body: Record<string, unknown> }) => api.updateSource(id, body),
    onSuccess: () => {
      refresh()
      toast('Source settings saved')
    },
    onError: (error) => toast(error.message, 'error'),
  })
  const run = useMutation({
    mutationFn: (id: number) => api.runSource(id),
    onSuccess: () => toast('Source run started'),
    onError: (error) => toast(error.message, 'error'),
  })
  const sync = useMutation({
    mutationFn: api.syncSources,
    onSuccess: (data) => {
      refresh()
      toast(`${data.created} sources added`)
    },
    onError: (error) => toast(error.message, 'error'),
  })

  return (
    <>
      <PageHeader
        title="Sources"
        description="Install stores from any country, test extraction rules, and manage schedules."
        actions={
          <Button loading={sync.isPending} onClick={() => sync.mutate()}>
            <RefreshCw size={14} /> Sync adapters
          </Button>
        }
      />
      <RegionalSettings />
      <SourcePacks />
      {sources.isPending && <Skeleton className="h-72" />}
      {sources.error && <ErrorNote error={sources.error} />}
      {sources.data && !sources.data.length && (
        <EmptyState
          icon={<Radio size={24} />}
          title="No sources registered"
          description="Choose a source pack above or add your first store."
        />
      )}
      <div
        className={cn(!!sources.data?.length && 'surface divide-y divide-[var(--border)] overflow-hidden')}
      >
        {sources.data?.map((source) => (
          <SourceRow
            key={source.id}
            source={source}
            onUpdate={(body) => update.mutate({ id: source.id, body })}
            onRun={() => run.mutate(source.id)}
            running={run.isPending && run.variables === source.id}
            saving={update.isPending && update.variables?.id === source.id}
          />
        ))}
      </div>
    </>
  )
}

function SourceRow({
  source,
  onUpdate,
  onRun,
  running,
  saving,
}: {
  source: SourceHealth
  onUpdate: (body: Record<string, unknown>) => void
  onRun: () => void
  running: boolean
  saving: boolean
}) {
  const tone =
    source.needs_attention || source.in_cooldown ? 'warn' : source.last_status === 'ok' ? 'down' : 'neutral'
  const [schedule, setSchedule] = useState(String(source.schedule_minutes))
  const [rate, setRate] = useState(String(source.rate_limit_rps))
  const [tier, setTier] = useState(source.default_tier)
  const needsSetup = source.needs_setup ?? []
  return (
    <article className="px-4 py-3.5">
      <div className="grid items-center gap-3 md:grid-cols-[minmax(0,1fr)_auto_auto_auto]">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-[15px] font-medium tracking-normal">{source.name}</h2>
            <Badge>{source.kind.replace('_', ' ')}</Badge>
            {source.config.opt_in && <Badge tone="warn">opt-in</Badge>}
            {!!needsSetup.length && <Badge tone="warn">needs setup</Badge>}
          </div>
          <p className="tnum mt-0.5 text-xs faint">{source.slug}</p>
          {source.config.notes && <p className="mt-1 max-w-2xl text-xs muted">{source.config.notes}</p>}
        </div>
        <div className="sm:text-right">
          <Badge tone={tone}>{source.in_cooldown ? 'cooldown' : (source.last_status ?? 'never run')}</Badge>
          <p className="mt-1 text-xs">
            {source.last_run_at ? (
              <span className="tnum text-[var(--cool)]">{ago(source.last_run_at)}</span>
            ) : (
              <span className="faint">No observations</span>
            )}
          </p>
        </div>
        <Toggle
          checked={source.enabled}
          onChange={(enabled) => onUpdate({ enabled })}
          label={`Enable ${source.name}`}
        />
        <Button
          size="sm"
          loading={running}
          onClick={onRun}
          disabled={!source.enabled || !!needsSetup.length}
          title={needsSetup.length ? `Add ${needsSetup.join(', ')} in Source settings first` : undefined}
        >
          <Play size={13} /> Run
        </Button>
      </div>
      {source.has_settings && (
        <details className="group mt-2" open={!!needsSetup.length && source.enabled}>
          <summary className="inline-flex cursor-pointer items-center gap-2 text-xs muted hover:text-[var(--text)]">
            Source settings
            <span className="faint">
              {needsSetup.length ? `missing ${needsSetup.join(', ')}` : 'keys and options this store uses'}
            </span>
          </summary>
          <SourceSettingsPanel sourceId={source.id} name={source.name} />
        </details>
      )}
      <details className="group mt-2">
        <summary className="inline-flex cursor-pointer items-center gap-2 text-xs muted hover:text-[var(--text)]">
          Schedule and limits
          <span className="tnum faint">
            every {source.schedule_minutes} min, {source.rate_limit_rps} req/s,{' '}
            {TIERS[source.default_tier] ?? source.default_tier}
          </span>
        </summary>
        <div className="mt-3 grid gap-3 sm:grid-cols-[1fr_1fr_1fr_auto]">
          <label className="space-y-1">
            <span className="text-xs faint">Schedule (minutes)</span>
            <Input
              type="number"
              min="10"
              max="10080"
              value={schedule}
              onChange={(event) => setSchedule(event.target.value)}
            />
          </label>
          <label className="space-y-1">
            <span className="text-xs faint">Rate limit (requests/sec)</span>
            <Input
              type="number"
              min="0.01"
              max="10"
              step="0.01"
              value={rate}
              onChange={(event) => setRate(event.target.value)}
            />
          </label>
          <label className="space-y-1">
            <span className="text-xs faint">Fetch tier</span>
            <Select value={tier} onChange={(event) => setTier(event.target.value)}>
              <option value="feed">Feed / API</option>
              <option value="http">HTTP</option>
              <option value="stealth_http">Stealth HTTP</option>
              <option value="browser">Browser (Obscura)</option>
              <option value="hardened_browser">Hardened browser</option>
            </Select>
          </label>
          <Button
            className="self-end"
            size="sm"
            loading={saving}
            onClick={() =>
              onUpdate({
                schedule_minutes: Number(schedule),
                rate_limit_rps: Number(rate),
                default_tier: tier,
              })
            }
          >
            Save
          </Button>
        </div>
      </details>
    </article>
  )
}

const TIERS: Record<string, string> = {
  feed: 'Feed / API',
  http: 'HTTP',
  stealth_http: 'Stealth HTTP',
  browser: 'Browser',
  hardened_browser: 'Hardened browser',
}
