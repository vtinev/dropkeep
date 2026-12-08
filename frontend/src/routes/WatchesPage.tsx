import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bell, BellOff, BellPlus, FlaskConical, Pencil, Play, Plus, Trash2 } from 'lucide-react'
import { PageHeader } from '@/components/Layout'
import { PromoWatchModal, scheduleLabel } from '@/components/PromoWatchModal'
import { WatchModal } from '@/components/WatchModal'
import { Badge, Button, EmptyState, ErrorNote, Modal, Skeleton, Toggle, useToast } from '@/components/ui'
import { api } from '@/lib/api'
import type { PromoSchedule, Watch, WatchTestResult } from '@/lib/api'
import { ago, cn, money, parseApiDate } from '@/lib/format'

export function WatchesPage() {
  const [creating, setCreating] = useState(() => new URLSearchParams(location.search).get('new') === '1')
  const [editing, setEditing] = useState<Watch | null>(null)
  const [testing, setTesting] = useState<Watch | null>(null)
  const [promoAlert, setPromoAlert] = useState<{ watch?: Watch } | null>(null)
  const client = useQueryClient()
  const toast = useToast()
  const watches = useQuery({ queryKey: ['watches'], queryFn: () => api.watches() })
  // Telegram's "Open in Dropkeep" links here with ?watch=<id>.
  const [focusId] = useState(() => Number(new URLSearchParams(location.search).get('watch')) || null)
  useEffect(() => {
    if (focusId && watches.data)
      document.getElementById(`watch-${focusId}`)?.scrollIntoView({ block: 'center' })
  }, [focusId, watches.data])
  const refresh = () => client.invalidateQueries({ queryKey: ['watches'] })
  const update = useMutation({
    mutationFn: ({ id, body }: { id: number; body: Record<string, unknown> }) => api.updateWatch(id, body),
    onSuccess: () => {
      refresh()
      toast('Watch updated')
    },
    onError: (error) => toast(error.message, 'error'),
  })
  const remove = useMutation({
    mutationFn: api.deleteWatch,
    onSuccess: () => {
      refresh()
      toast('Watch deleted')
    },
    onError: (error) => toast(error.message, 'error'),
  })
  const run = useMutation({
    mutationFn: api.runWatch,
    onSuccess: (result) => {
      refresh()
      if (result.sent === undefined) toast('Watch run started')
      else if (result.sent)
        toast(`Sent ${result.matches} matching offer${result.matches === 1 ? '' : 's'} to Telegram`)
      else if (!result.matches) toast('No current offers match this alert')
      else toast('Could not send to Telegram - check pairing in Settings', 'error')
    },
    onError: (error) => toast(error.message, 'error'),
  })
  const mute = useMutation({
    mutationFn: ({ id, hours }: { id: number; hours: number }) => api.muteWatch(id, hours),
    onSuccess: () => {
      refresh()
      toast('Mute updated')
    },
    onError: (error) => toast(error.message, 'error'),
  })

  return (
    <>
      <PageHeader
        title="Watches"
        description="Price drops, restocks, and newly matching listings."
        actions={
          <>
            <Button onClick={() => setPromoAlert({})}>
              <BellPlus size={15} /> Promotion alert
            </Button>
            <Button variant="primary" onClick={() => setCreating(true)}>
              <Plus size={15} /> New watch
            </Button>
          </>
        }
      />
      {watches.isPending && <Skeleton className="h-40" />}
      {watches.error && <ErrorNote error={watches.error} />}
      {watches.data?.length ? (
        <div className="surface divide-y divide-[var(--border)] overflow-hidden">
          {watches.data.map((watch) => (
            <WatchRow
              key={watch.id}
              watch={watch}
              highlighted={watch.id === focusId}
              busy={run.isPending && run.variables === watch.id}
              onToggle={(enabled) => update.mutate({ id: watch.id, body: { enabled } })}
              onEdit={() => (watch.type === 'promotion' ? setPromoAlert({ watch }) : setEditing(watch))}
              onTest={() => setTesting(watch)}
              onRun={() => run.mutate(watch.id)}
              onMute={() => mute.mutate({ id: watch.id, hours: watch.muted_until ? 0 : 24 })}
              onDelete={() => {
                if (confirm(`Delete “${watch.name}”?`)) remove.mutate(watch.id)
              }}
            />
          ))}
        </div>
      ) : (
        !watches.isPending && (
          <EmptyState
            icon={<Bell size={24} />}
            title="Nothing tracked yet"
            description="Create a search watch here, or track a product from search results."
            action={<Button onClick={() => setCreating(true)}>Create your first watch</Button>}
          />
        )
      )}
      <WatchModal
        open={creating}
        onClose={() => setCreating(false)}
        allowTypeSwitch
        onPromotion={() => {
          setCreating(false)
          setPromoAlert({})
        }}
      />
      <WatchModal open={!!editing} watch={editing ?? undefined} onClose={() => setEditing(null)} />
      {testing && <TestWatchModal watch={testing} onClose={() => setTesting(null)} />}
      <PromoWatchModal open={!!promoAlert} watch={promoAlert?.watch} onClose={() => setPromoAlert(null)} />
    </>
  )
}

function WatchRow({
  watch,
  busy,
  highlighted,
  onToggle,
  onEdit,
  onTest,
  onRun,
  onMute,
  onDelete,
}: {
  watch: Watch
  busy: boolean
  highlighted?: boolean
  onToggle: (enabled: boolean) => void
  onEdit: () => void
  onTest: () => void
  onRun: () => void
  onMute: () => void
  onDelete: () => void
}) {
  const bounds = [
    watch.criteria.min_price_eur != null && `from ${money(Number(watch.criteria.min_price_eur))}`,
    watch.criteria.max_price_eur != null && `up to ${money(Number(watch.criteria.max_price_eur))}`,
  ]
    .filter(Boolean)
    .join(', ')
  const muted = Boolean(watch.muted_until && parseApiDate(watch.muted_until) > new Date())
  const schedule =
    watch.type === 'promotion'
      ? `${scheduleLabel(watch.criteria.schedule as PromoSchedule | undefined, watch.check_interval_minutes)} via Telegram`
      : `Every ${watch.check_interval_minutes < 60 ? `${watch.check_interval_minutes} min` : `${watch.check_interval_minutes / 60} h`}`
  return (
    <article
      id={`watch-${watch.id}`}
      className={cn(
        'grid grid-cols-[auto_minmax(0,1fr)] items-start gap-x-4 gap-y-3 px-4 py-3.5',
        'lg:grid-cols-[auto_minmax(0,1fr)_11rem_auto] lg:items-center',
        highlighted && 'bg-[var(--accent-soft)]',
        !watch.enabled && 'opacity-70',
      )}
    >
      <div className="pt-0.5 lg:pt-0">
        <Toggle checked={watch.enabled} onChange={onToggle} label={`Enable ${watch.name}`} />
      </div>
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="break-words text-[15px] font-medium tracking-normal">{watch.name}</h2>
          <Badge tone={watch.type === 'product' ? 'accent' : 'neutral'}>{watch.type.replace('_', ' ')}</Badge>
          {muted && (
            <Badge tone="warn">Muted until {parseApiDate(watch.muted_until!).toLocaleString()}</Badge>
          )}
        </div>
        <p className="mt-0.5 text-sm muted">
          {watch.type === 'promotion'
            ? promoSummary(watch)
            : [
                watch.query ||
                  (watch.target_price_eur
                    ? `Target ${money(watch.target_price_eur)}`
                    : `${watch.drop_threshold_pct}% drop`),
                bounds,
              ]
                .filter(Boolean)
                .join(', ')}
        </p>
      </div>
      <dl className="col-start-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs lg:col-start-auto">
        <dt className="faint">{watch.type === 'promotion' ? 'Sends' : 'Checks'}</dt>
        <dd className="muted">{schedule}</dd>
        <dt className="faint">Checked</dt>
        <dd>
          {watch.last_checked_at ? (
            <span className="tnum text-[var(--cool)]">{ago(watch.last_checked_at)}</span>
          ) : (
            <span className="faint">not yet</span>
          )}
        </dd>
        <dt className="faint">Last alert</dt>
        <dd>
          {watch.last_triggered_at ? (
            <span className="tnum muted">{ago(watch.last_triggered_at)}</span>
          ) : (
            <span className="faint">none yet</span>
          )}
        </dd>
      </dl>
      <div className="col-start-2 flex flex-wrap items-center gap-1 lg:col-start-auto lg:justify-end">
        <Button size="sm" variant="ghost" onClick={onEdit}>
          <Pencil size={13} /> Edit
        </Button>
        <Button size="sm" variant="ghost" onClick={onTest}>
          <FlaskConical size={13} /> Test
        </Button>
        <Button size="sm" variant="ghost" loading={busy} disabled={!watch.enabled} onClick={onRun}>
          <Play size={13} /> Run now
        </Button>
        <Button size="sm" variant="ghost" onClick={onMute}>
          <BellOff size={13} /> {muted ? 'Unmute' : 'Mute 24h'}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          className="text-[var(--bad)] hover:bg-[var(--bad-soft)]"
          onClick={onDelete}
        >
          <Trash2 size={13} /> Delete
        </Button>
      </div>
    </article>
  )
}

function promoSummary(watch: Watch): string {
  const criteria = watch.criteria as {
    keywords?: string[]
    exclude?: string[]
    skip_suspicious?: boolean
    chains?: string[]
    categories?: string[]
    min_discount?: number | null
    max_price_eur?: number | null
  }
  const bits = [
    criteria.keywords?.length ? criteria.keywords.join(', ') : 'Any product',
    criteria.exclude?.length ? `not ${criteria.exclude.join(', ')}` : null,
    criteria.chains?.length
      ? `${criteria.chains.length} store${criteria.chains.length === 1 ? '' : 's'}`
      : 'all stores',
    criteria.categories?.length ? criteria.categories.join(', ') : null,
    criteria.min_discount ? `≥ ${criteria.min_discount}% off` : null,
    criteria.max_price_eur != null ? `≤ ${money(criteria.max_price_eur)}` : null,
    criteria.skip_suspicious ? 'real discounts only' : null,
  ]
  return bits.filter(Boolean).join(', ')
}

function TestWatchModal({ watch, onClose }: { watch: Watch; onClose: () => void }) {
  const test = useQuery({ queryKey: ['watch-test', watch.id], queryFn: () => api.testWatch(watch.id) })
  return (
    <Modal open onClose={onClose} title={`Matches for ${watch.name}`} wide>
      {test.isPending && (
        <p className="text-sm muted">
          Checking stored {watch.type === 'promotion' ? 'promotions' : 'listings'}…
        </p>
      )}
      {test.error && <ErrorNote error={test.error} />}
      {test.data && !test.data.length && (
        <EmptyState
          title="No current matches"
          description="The watch is valid; no stored listing currently satisfies every criterion."
        />
      )}
      <div className="space-y-2">
        {test.data?.map((result: WatchTestResult) => (
          <a
            key={`${result.kind}:${result.id}`}
            href={result.url}
            target="_blank"
            rel="noreferrer"
            className="flex items-center justify-between gap-3 rounded-[var(--radius-control)] border border-[var(--border)] p-3 hover:bg-[var(--surface-hover)]"
          >
            <span className="min-w-0">
              <span className="line-clamp-2 text-sm">{result.title}</span>
              <span className="text-xs faint">
                {[result.source_name, result.seller, result.kind].filter(Boolean).join(', ')}
              </span>
            </span>
            <strong className="tnum shrink-0 text-sm font-medium">{money(result.price_eur)}</strong>
          </a>
        ))}
      </div>
    </Modal>
  )
}
