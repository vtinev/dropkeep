import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowRight,
  Check,
  ExternalLink,
  GitMerge,
  PackageSearch,
  Play,
  Radio,
  RefreshCw,
  X,
} from 'lucide-react'
import { SourcePacks } from '@/components/SourcePacks'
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
import type { MatchCandidate, SourceHealth } from '@/lib/api'
import { Link } from '@/lib/router'
import { ago, money } from '@/lib/format'

export function SourcesPage() {
  const client = useQueryClient()
  const toast = useToast()
  const sources = useQuery({
    queryKey: ['sources-health'],
    queryFn: api.sourcesHealth,
    refetchInterval: 30_000,
  })
  const matches = useQuery({ queryKey: ['matches', 'pending'], queryFn: () => api.matches() })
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
  const decide = useMutation({
    mutationFn: ({ id, decision }: { id: number; decision: 'approve' | 'reject' }) =>
      api.decideMatch(id, decision),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ['matches'] })
      client.invalidateQueries({ queryKey: ['overview'] })
      toast('Match decision saved')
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
      {matches.error && (
        <div className="mb-5">
          <ErrorNote error={matches.error} />
        </div>
      )}
      {!!matches.data?.length && (
        <section className="surface mb-5 overflow-hidden">
          <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-3">
            <div>
              <h2 className="flex items-center gap-2 font-semibold">
                <GitMerge size={16} /> Are these the same product?
              </h2>
              <p className="mt-1 text-xs muted">
                Confirm whether the new store offer belongs in the existing product’s price comparison.
              </p>
            </div>
            <Badge tone="warn">{matches.data.length} pending</Badge>
          </div>
          <div className="divide-y divide-[var(--border)]">
            {matches.data.map((match) => (
              <MatchReview
                key={match.id}
                match={match}
                deciding={
                  decide.isPending && decide.variables?.id === match.id ? decide.variables.decision : null
                }
                onDecide={(decision) => decide.mutate({ id: match.id, decision })}
              />
            ))}
          </div>
        </section>
      )}
      {sources.isPending && <Skeleton className="h-72" />}
      {sources.error && <ErrorNote error={sources.error} />}
      {sources.data && !sources.data.length && (
        <EmptyState
          icon={<Radio size={24} />}
          title="No sources registered"
          description="Choose a source pack above or add your first store."
        />
      )}
      <div className="space-y-3">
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

function MatchReview({
  match,
  deciding,
  onDecide,
}: {
  match: MatchCandidate
  deciding: 'approve' | 'reject' | null
  onDecide: (decision: 'approve' | 'reject') => void
}) {
  const condition =
    match.offer.condition && match.offer.condition !== 'unknown'
      ? match.offer.condition
      : ['retailer', 'aggregator'].includes(match.offer.source_kind)
        ? 'new'
        : null
  return (
    <article className="p-4 sm:p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Badge tone="accent">{Math.round(match.similarity * 100)}% similar</Badge>
          {match.verdict && <Badge>{match.verdict}</Badge>}
        </div>
        {match.reason && <p className="text-xs muted">Assessment: {match.reason}</p>}
      </div>
      <div className="grid items-stretch gap-3 lg:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)]">
        <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-subtle)] p-3">
          <p className="mb-2 text-xs font-medium uppercase tracking-wide faint">New store offer</p>
          <div className="flex gap-3">
            <ProductImage src={match.offer.image_url} />
            <div className="min-w-0 flex-1">
              {match.offer.url && match.offer.url !== '#' ? (
                <a
                  href={match.offer.url}
                  target="_blank"
                  rel="noreferrer"
                  className="line-clamp-2 text-sm font-medium hover:text-[var(--accent)]"
                >
                  {match.offer.title} <ExternalLink size={11} className="inline" />
                </a>
              ) : (
                <p className="line-clamp-2 text-sm font-medium">{match.offer.title}</p>
              )}
              <p className="mt-1 text-xs muted">
                {match.offer.source_name}
                {match.offer.seller ? ` · ${match.offer.seller}` : ''}
              </p>
              <div className="mt-3 flex items-center justify-between gap-2">
                <strong className="tnum">{money(match.offer.price_eur)}</strong>
                {condition && <Badge>{condition}</Badge>}
              </div>
            </div>
          </div>
        </div>
        <div className="hidden items-center text-[var(--accent)] lg:flex">
          <ArrowRight size={20} />
        </div>
        <div className="rounded-xl border border-[var(--accent)]/30 bg-[var(--accent-soft)]/35 p-3">
          <p className="mb-2 text-xs font-medium uppercase tracking-wide text-[var(--accent)]">
            Existing PriceWatch product
          </p>
          <div className="flex gap-3">
            <ProductImage src={match.product.image_url} />
            <div className="min-w-0 flex-1">
              <Link
                to={`/product/${match.product.id}`}
                className="line-clamp-2 text-sm font-medium hover:text-[var(--accent)]"
              >
                {match.product.title}
              </Link>
              <p className="mt-1 text-xs muted">
                {match.product.offer_count} existing {match.product.offer_count === 1 ? 'offer' : 'offers'} ·
                best {money(match.product.best_price_eur)}
              </p>
              {!!match.product.offers.length && (
                <div className="mt-2 space-y-1">
                  {match.product.offers.map((offer) => (
                    <a
                      key={offer.id}
                      href={offer.url}
                      target="_blank"
                      rel="noreferrer"
                      className="flex items-center justify-between gap-2 text-xs hover:text-[var(--accent)]"
                    >
                      <span className="truncate">
                        {offer.source_name} · {offer.title}
                      </span>
                      <span className="shrink-0 tnum">{money(offer.price_eur)}</span>
                    </a>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
      <div className="mt-4 flex flex-wrap justify-end gap-2">
        <Button
          size="sm"
          variant="ghost"
          loading={deciding === 'reject'}
          disabled={deciding !== null}
          onClick={() => onDecide('reject')}
        >
          <X size={13} /> Different product
        </Button>
        <Button
          size="sm"
          variant="primary"
          loading={deciding === 'approve'}
          disabled={deciding !== null}
          onClick={() => onDecide('approve')}
        >
          <Check size={13} /> Same product
        </Button>
      </div>
    </article>
  )
}

function ProductImage({ src }: { src: string | null }) {
  return (
    <div className="grid h-24 w-24 shrink-0 place-items-center overflow-hidden rounded-lg border border-[var(--border)] bg-[var(--surface)]">
      {src ? (
        <img src={src} alt="" className="h-full w-full object-contain" />
      ) : (
        <PackageSearch size={24} className="faint" />
      )}
    </div>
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
  return (
    <article className="surface p-4">
      <div className="grid items-center gap-3 sm:grid-cols-[1fr_auto_auto_auto]">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="font-medium">{source.name}</h2>
            <Badge>{source.kind.replace('_', ' ')}</Badge>
            {source.config.opt_in && <Badge tone="warn">opt-in</Badge>}
          </div>
          <p className="mt-1 text-xs faint">{source.slug}</p>
          {source.config.notes && <p className="mt-1 max-w-2xl text-xs muted">{source.config.notes}</p>}
        </div>
        <div className="sm:text-right">
          <Badge tone={tone}>{source.in_cooldown ? 'cooldown' : (source.last_status ?? 'never run')}</Badge>
          <p className="mt-1 text-xs faint">
            {source.last_run_at ? ago(source.last_run_at) : 'No observations'}
          </p>
        </div>
        <Toggle
          checked={source.enabled}
          onChange={(enabled) => onUpdate({ enabled })}
          label={`Enable ${source.name}`}
        />
        <Button size="sm" loading={running} onClick={onRun} disabled={!source.enabled}>
          <Play size={13} /> Run
        </Button>
      </div>
      <div className="mt-3 grid gap-3 border-t border-[var(--border)] pt-3 sm:grid-cols-[1fr_1fr_1fr_auto]">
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
            onUpdate({ schedule_minutes: Number(schedule), rate_limit_rps: Number(rate), default_tier: tier })
          }
        >
          Save
        </Button>
      </div>
    </article>
  )
}
