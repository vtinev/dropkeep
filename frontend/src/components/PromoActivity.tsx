import { useEffect, useState } from 'react'
import { CircleCheck, FileText, Sparkles, Store, TriangleAlert, X } from 'lucide-react'
import { Badge, SourceChip, Spinner } from '@/components/ui'
import type { PromoActivity, PromoActivitySource } from '@/lib/api'
import { cn, parseApiDate, regionalLocale } from '@/lib/format'

const clock = {
  format: (date: Date) =>
    date.toLocaleTimeString(regionalLocale(), { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
}

function duration(seconds: number | null | undefined): string {
  if (seconds == null) return ''
  if (seconds < 60) return `${Math.round(seconds)}s`
  const minutes = Math.floor(seconds / 60)
  return `${minutes}m ${String(Math.round(seconds % 60)).padStart(2, '0')}s`
}

function since(iso: string | null | undefined, until?: string | null): number | null {
  if (!iso) return null
  const end = until ? parseApiDate(until).getTime() : Date.now()
  return Math.max(0, (end - parseApiDate(iso).getTime()) / 1000)
}

function tokens(count: number): string {
  return count >= 10_000 ? `${Math.round(count / 1000)}k` : count.toLocaleString(regionalLocale())
}

function Bar({ value, max }: { value: number; max: number }) {
  const pct = max > 0 ? Math.min(100, (value / max) * 100) : 0
  return (
    <div
      className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]"
      role="progressbar"
      aria-valuenow={value}
      aria-valuemax={max}
    >
      <div
        className="h-full rounded-full bg-[var(--accent)] transition-[width] duration-500"
        style={{ width: `${pct}%` }}
      />
    </div>
  )
}

function storeChip(run: PromoActivitySource) {
  const failed = run.status === 'error' || run.status === 'blocked'
  const status =
    run.state === 'running' ? 'running' : failed ? 'error' : run.status === 'degraded' ? 'degraded' : 'done'
  const detail =
    run.state === 'running'
      ? duration(run.seconds)
      : run.status === 'skipped'
        ? 'skipped'
        : failed
          ? run.status
          : `${run.promotions ?? 0}`
  const title =
    run.error ??
    (run.state === 'done'
      ? `${run.promotions ?? 0} offers, ${run.brochures ?? 0} brochures, ${run.requests ?? 0} requests`
      : undefined)
  return <SourceChip key={run.slug} label={run.name} status={status} detail={detail} error={title} />
}

/** Live view of a promotions refresh: which stores are being pulled, the
 * brochure being read, and what the AI model is doing. */
export function PromoActivityPanel({ data, onDismiss }: { data: PromoActivity; onDismiss?: () => void }) {
  // Tick once a second so elapsed times move between polls.
  const [, setTick] = useState(0)
  useEffect(() => {
    if (!data.active) return
    const id = setInterval(() => setTick((n) => n + 1), 1000)
    return () => clearInterval(id)
  }, [data.active])

  const { refresh, ai, brochure } = data
  const total = refresh?.total ?? data.sources.length
  const running = data.sources.filter((s) => s.state === 'running')
  const finished = data.sources.filter((s) => s.state === 'done')
  const queued = data.sources.filter((s) => s.state === 'queued').length
  const storesBusy = !!refresh && !refresh.finished_at
  const failed = finished.filter((s) => s.status === 'error' || s.status === 'blocked').length
  const offers = finished.reduce((n, s) => n + (s.promotions ?? 0), 0)

  const title = storesBusy
    ? `Checking stores · ${data.done} of ${total} done`
    : brochure
      ? 'Reading brochures'
      : running.length
        ? `Updating ${running.map((s) => s.name).join(', ')}`
        : data.active
          ? 'AI model working'
          : 'Refresh finished'

  return (
    <section className="surface space-y-3 p-4" aria-live="polite" aria-label="Refresh progress">
      <div className="flex items-start gap-3">
        <span className="mt-0.5 shrink-0">
          {data.active ? (
            <Spinner className="text-[var(--accent)]" />
          ) : failed ? (
            <TriangleAlert size={16} className="text-amber-500" />
          ) : (
            <CircleCheck size={16} className="text-[var(--color-down)]" />
          )}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline gap-x-2">
            <h2 className="text-sm font-semibold">{title}</h2>
            {refresh && (
              <span className="text-xs faint tnum">
                {duration(since(refresh.started_at, refresh.finished_at))}
                {!storesBusy &&
                  ` · ${offers} offers from ${finished.length} stores${failed ? `, ${failed} failed` : ''}`}
              </span>
            )}
          </div>
          {storesBusy && (
            <div className="mt-2">
              <Bar value={data.done} max={total} />
            </div>
          )}
        </div>
        {!data.active && onDismiss && (
          <button
            type="button"
            onClick={onDismiss}
            className="rounded p-1 faint hover:bg-[var(--surface-hover)]"
            aria-label="Hide progress"
          >
            <X size={14} />
          </button>
        )}
      </div>

      {(running.length > 0 || finished.length > 0) && (
        <div className="flex gap-2">
          <Store size={14} className="mt-1.5 shrink-0 faint" />
          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
            {running.map(storeChip)}
            {finished.map(storeChip)}
            {queued > 0 && <span className="text-xs faint">+{queued} waiting</span>}
          </div>
        </div>
      )}

      {(brochure || data.brochure_queue > 0) && (
        <div className="flex gap-2">
          <FileText size={14} className="mt-0.5 shrink-0 faint" />
          <div className="min-w-0 flex-1 space-y-1.5">
            {brochure ? (
              <>
                <div className="flex flex-wrap items-baseline gap-x-2 text-sm">
                  <span className="truncate">{brochure.title}</span>
                  <Badge tone={brochure.reader === 'vision' ? 'accent' : 'neutral'}>
                    {brochure.reader === 'vision' ? 'AI vision' : 'PDF text'}
                  </Badge>
                  <span className="text-xs faint tnum">
                    {brochure.pages ? `page ${brochure.page} of ${brochure.pages}` : 'downloading…'} ·{' '}
                    {brochure.items} products · {duration(brochure.seconds)}
                  </span>
                </div>
                {brochure.pages ? <Bar value={brochure.page} max={brochure.pages} /> : null}
              </>
            ) : null}
            {data.brochure_queue > (brochure ? 1 : 0) && (
              <p className="text-xs faint">
                {data.brochure_queue - (brochure ? 1 : 0)} more brochure(s) queued
              </p>
            )}
          </div>
        </div>
      )}

      <div className="flex gap-2">
        <Sparkles
          size={14}
          className={cn('mt-0.5 shrink-0', ai.active.length ? 'text-[var(--accent)]' : 'faint')}
        />
        <div className="min-w-0 flex-1 space-y-1 text-xs">
          <div className="flex flex-wrap items-baseline gap-x-2">
            <span className="font-medium">AI</span>
            <span className="muted">
              {ai.vision_model !== ai.model ? `${ai.model} / ${ai.vision_model}` : ai.model}
            </span>
            <span className="faint">({ai.provider === 'lm_studio' ? 'LM Studio' : 'Ollama'})</span>
            {ai.available === false && <Badge tone="warn">not reachable</Badge>}
          </div>
          {ai.active.map((call, i) => (
            <div key={i} className="flex items-center gap-1.5">
              <span className="inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--accent)]" />
              <span>
                {call.purpose ??
                  (call.kind === 'embed'
                    ? 'Embedding'
                    : call.kind === 'vision'
                      ? 'Reading an image'
                      : 'Generating')}
              </span>
              <span className="faint tnum">{duration(call.seconds)}</span>
            </div>
          ))}
          {!ai.active.length && (
            <p className="faint">{data.active ? 'Idle - no model call right now' : 'Idle'}</p>
          )}
          <p className="faint tnum">
            {ai.calls_this_refresh != null && `${ai.calls_this_refresh} calls this refresh · `}
            {ai.calls} since start
            {ai.failed > 0 && ` (${ai.failed} failed)`}
            {ai.avg_seconds != null && ` · avg ${duration(ai.avg_seconds)}`}
            {ai.waiting > 0 && ` · ${ai.waiting} waiting`}
            {ai.tokens_in + ai.tokens_out > 0 &&
              ` · ${tokens(ai.tokens_in)} in / ${tokens(ai.tokens_out)} out tokens`}
          </p>
        </div>
      </div>

      {data.events.length > 0 && (
        <details className="text-xs">
          <summary className="cursor-pointer select-none faint hover:text-[var(--text)]">
            Activity log
          </summary>
          <ul className="mt-2 space-y-1">
            {data.events.map((event, i) => (
              <li key={`${event.at}-${i}`} className="flex gap-2">
                <span className="faint tnum shrink-0">{clock.format(parseApiDate(event.at))}</span>
                <span className={cn(event.tone === 'warn' && 'text-amber-600 dark:text-amber-400')}>
                  {event.text}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  )
}
