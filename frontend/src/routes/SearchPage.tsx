import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { AlertTriangle, BellPlus, BrainCircuit, Check, Circle, Link2, Search, SlidersHorizontal } from 'lucide-react'
import { CardSkeleton, ResultCard } from '@/components/ResultCard'
import { PageHeader } from '@/components/Layout'
import { Button, Checkbox, EmptyState, ErrorNote, Input, Modal, Select, useToast } from '@/components/ui'
import { api, streamSearch } from '@/lib/api'
import type { SearchResult } from '@/lib/api'
import { useRouter } from '@/lib/router'

type QueryProgress = {
  status: 'connecting' | 'active' | 'complete'
  label: string
  detail?: string
  method?: 'ai' | 'rules'
}

type SourceProgress = Record<string, { status: 'searching' | 'done' | 'error'; count: number; error?: string }>

export function SearchPage() {
  const [draft, setDraft] = useState(() => new URLSearchParams(location.search).get('q') ?? '')
  const [kind, setKind] = useState('')
  const [maxPrice, setMaxPrice] = useState('')
  const [minPrice, setMinPrice] = useState('')
  const [submitted, setSubmitted] = useState(() => draft ? { query: draft, kind: '', minPrice: '', maxPrice: '' } : null)
  const [results, setResults] = useState<SearchResult[]>([])
  const [pending, setPending] = useState(false)
  const [searched, setSearched] = useState(false)
  const [searchError, setSearchError] = useState('')
  const [queryProgress, setQueryProgress] = useState<QueryProgress>({ status: 'connecting', label: 'Connecting to search…' })
  const [sourceProgress, setSourceProgress] = useState<SourceProgress>({})
  const [trackSeed, setTrackSeed] = useState<string | null>(null)
  const [trackUrl, setTrackUrl] = useState(false)
  const [hiddenSellers, setHiddenSellers] = useState<string[]>([])
  const toast = useToast()
  const { navigate } = useRouter()

  useEffect(() => {
    if (!submitted) return
    setResults([])
    setPending(true)
    setSearched(true)
    setSearchError('')
    setQueryProgress({ status: 'connecting', label: 'Connecting to search…' })
    setSourceProgress({})
    history.replaceState({}, '', `/?q=${encodeURIComponent(submitted.query)}`)
    return streamSearch(
      { q: submitted.query, kind: submitted.kind || undefined, min_price: submitted.minPrice || undefined, max_price: submitted.maxPrice || undefined },
      (event) => {
        if (event.type === 'progress' && event.stage === 'query') {
          setQueryProgress({ status: event.status, label: event.label, detail: event.detail, method: event.method })
        }
        if (event.type === 'start') {
          setSourceProgress(Object.fromEntries(event.sources.map((source) => [source, { status: 'searching', count: 0 }])))
        }
        if (event.type === 'results') {
          setResults((current) => [...current, ...event.results])
          setSourceProgress((current) => ({
            ...current,
            [event.source]: {
              status: event.error ? 'error' : 'done',
              count: event.results.length,
              ...(event.error ? { error: event.error } : {}),
            },
          }))
        }
        if (event.type === 'error') setSearchError(event.error)
        if (event.type === 'done' || event.type === 'error') setPending(false)
      },
    )
  }, [submitted])

  const sorted = useMemo(
    () => results.filter((result) => !result.seller || !hiddenSellers.includes(result.seller)).sort((a, b) => b.relevance_score - a.relevance_score || (a.price_eur ?? Infinity) - (b.price_eur ?? Infinity)),
    [results, hiddenSellers],
  )

  return (
    <>
      <PageHeader
        title="Find the right price"
        description="Search enabled shops and marketplaces at once. Exact model and capacity variants are enforced."
        actions={<><Button onClick={() => setTrackUrl(true)}><Link2 size={15} /> Track URL</Button>{searched && submitted && <Button onClick={() => setTrackSeed(submitted.query)}><BellPlus size={15} /> Track this search</Button>}</>}
      />
      <form
        className="surface mb-6 flex flex-col gap-3 p-3 sm:flex-row"
        onSubmit={(event) => {
          event.preventDefault()
          setSubmitted({ query: draft.trim(), kind, minPrice, maxPrice })
        }}
      >
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 faint" size={17} />
          <Input
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="iPhone 15 Pro, ThinkPad T14…"
            className="pl-10"
            autoFocus
          />
        </div>
        <Select value={kind} onChange={(event) => setKind(event.target.value)} aria-label="Result type">
          <option value="">Products & used</option>
          <option value="offer">New products</option>
          <option value="secondhand">Secondhand</option>
        </Select>
        <Input
          value={minPrice}
          onChange={(event) => setMinPrice(event.target.value)}
          type="number"
          min="0"
          placeholder="Min €"
          className="sm:w-28"
          aria-label="Minimum price"
        />
        <Input
          value={maxPrice}
          onChange={(event) => setMaxPrice(event.target.value)}
          type="number"
          min="0"
          placeholder="Max €"
          className="sm:w-28"
          aria-label="Maximum price"
        />
        <Button type="submit" variant="primary" disabled={!draft.trim()}>
          <SlidersHorizontal size={15} /> Search
        </Button>
      </form>

      {pending && <SearchProgressPanel query={queryProgress} sources={sourceProgress} resultCount={results.length} />}
      {!searched && <EmptyState icon={<Search size={24} />} title="Start with a product or model" description="Results arrive source by source, so you can act without waiting for the slowest shop." />}
      {searchError && <ErrorNote error={searchError} />}
      {searched && !pending && !searchError && !sorted.length && <EmptyState title="No matches found" description="Try a shorter product name or loosen the price filter." />}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {sorted.map((result, index) => (
          <ResultCard
            key={`${result.source_slug}:${result.id ?? result.url}:${index}`}
            result={result}
            onTrack={() => setTrackSeed(submitted?.query || result.title)}
            onHideSeller={(seller) => { setHiddenSellers((current) => current.includes(seller) ? current : [...current, seller]); toast(`Hidden results from ${seller}`) }}
          />
        ))}
        {pending && !sorted.length && Array.from({ length: 4 }, (_, index) => <CardSkeleton key={index} />)}
      </div>
      <TrackSearchModal
        open={trackSeed !== null}
        initialQuery={trackSeed ?? submitted?.query ?? draft}
        initialMinPrice={submitted?.minPrice ?? ''}
        initialMaxPrice={submitted?.maxPrice ?? ''}
        initialExcludeSellers={hiddenSellers}
        onClose={() => setTrackSeed(null)}
        onCreated={() => { setTrackSeed(null); toast('Saved search created; selected sources will be checked on schedule') }}
      />
      <TrackUrlModal open={trackUrl} onClose={() => setTrackUrl(false)} onTracked={(result) => { setTrackUrl(false); toast(result.created ? 'Watch created' : 'Existing watch updated'); navigate(result.product_id ? `/product/${result.product_id}` : '/watches') }} />
    </>
  )
}

function SearchProgressPanel({ query, sources, resultCount }: { query: QueryProgress; sources: SourceProgress; resultCount: number }) {
  const entries = Object.entries(sources)
  const finished = entries.filter(([, source]) => source.status !== 'searching').length
  const total = entries.length
  const percent = total ? Math.round((finished / total) * 100) : query.status === 'complete' ? 8 : 3

  return (
    <section className="surface mb-4 overflow-hidden" aria-live="polite" aria-label="Search progress">
      <div className="h-1 bg-[var(--bg-subtle)]">
        <div className="h-full bg-[var(--accent)] transition-[width] duration-500" style={{ width: `${percent}%` }} role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} />
      </div>
      <div className="p-4">
        <div className="flex items-start gap-3">
          <span className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-full bg-[var(--accent-soft)] text-[var(--accent)]">
            <BrainCircuit size={17} />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-medium">{query.label}</p>
              {query.method && <span className="rounded-full bg-[var(--bg-subtle)] px-2 py-0.5 text-[11px] muted">{query.method === 'ai' ? 'Local AI' : 'Rule-based fallback'}</span>}
            </div>
            {query.detail && <p className="mt-0.5 text-xs muted">{query.detail}</p>}
          </div>
          <span className="shrink-0 text-xs tnum muted">{total ? `${finished}/${total} sources` : 'Preparing'}</span>
        </div>

        {!!entries.length && (
          <div className="mt-4 border-t border-[var(--border)] pt-3">
            <div className="mb-2 flex items-center justify-between text-xs muted">
              <span>Sources are searched in parallel</span>
              <span className="tnum">{resultCount} {resultCount === 1 ? 'match' : 'matches'} found</span>
            </div>
            <div className="flex flex-wrap gap-2">
              {entries.map(([slug, source]) => (
                <span key={slug} title={source.error} className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-subtle)] px-2.5 py-1 text-xs">
                  {source.status === 'done' ? <Check size={12} className="text-[var(--color-down)]" /> : source.status === 'error' ? <AlertTriangle size={12} className="text-[var(--color-up)]" /> : <Circle size={10} className="animate-pulse text-[var(--accent)]" fill="currentColor" />}
                  <span>{slug}</span>
                  {source.status !== 'searching' && <span className="faint tnum">{source.status === 'error' ? 'failed' : source.count}</span>}
                </span>
              ))}
            </div>
          </div>
        )}
      </div>
    </section>
  )
}

function TrackUrlModal({ open, onClose, onTracked }: { open: boolean; onClose: () => void; onTracked: (result: import('@/lib/api').TrackUrlResult) => void }) {
  const [url, setUrl] = useState('')
  const [notifyOn, setNotifyOn] = useState('any_drop')
  const [target, setTarget] = useState('')
  const [threshold, setThreshold] = useState('5')
  const track = useMutation({ mutationFn: () => api.trackUrl({ url, notify_on: notifyOn, target_price_eur: target ? Number(target) : undefined, drop_threshold_pct: Number(threshold), check_interval_minutes: 240 }), onSuccess: onTracked })
  useEffect(() => { if (!open) setUrl('') }, [open])
  return <Modal open={open} onClose={onClose} title="Track a URL">
    <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); track.mutate() }}>
      <p className="text-sm muted">Paste a product or listing URL from any configured source. PriceWatch will identify, save, and schedule it.</p>
      <label className="block space-y-1.5"><span className="text-sm font-medium">Product or listing URL</span><Input type="url" value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://…" autoFocus required /></label>
      <div className="grid grid-cols-2 gap-3"><label className="space-y-1.5"><span className="text-sm font-medium">Notify when</span><Select value={notifyOn} onChange={(event) => setNotifyOn(event.target.value)}><option value="any_drop">Price drops</option><option value="below_target">Below target</option><option value="restock">Back in stock</option></Select></label><label className="space-y-1.5"><span className="text-sm font-medium">Target (€)</span><Input type="number" min="0" value={target} onChange={(event) => setTarget(event.target.value)} required={notifyOn === 'below_target'} /></label></div>
      <label className="block space-y-1.5"><span className="text-sm font-medium">Minimum drop (%)</span><Input type="number" min="0" max="100" value={threshold} onChange={(event) => setThreshold(event.target.value)} /></label>
      {track.error && <ErrorNote error={track.error} />}
      <div className="flex justify-end gap-2"><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button><Button type="submit" variant="primary" loading={track.isPending} disabled={!url.trim()}>Inspect and track</Button></div>
    </form>
  </Modal>
}

function TrackSearchModal({ open, initialQuery, initialMinPrice, initialMaxPrice, initialExcludeSellers, onClose, onCreated }: { open: boolean; initialQuery: string; initialMinPrice: string; initialMaxPrice: string; initialExcludeSellers: string[]; onClose: () => void; onCreated: () => void }) {
  const [watchQuery, setWatchQuery] = useState(initialQuery)
  // null means every eligible source; [] means the user explicitly selected none.
  const [selected, setSelected] = useState<number[] | null>(null)
  const [interval, setInterval] = useState('60')
  const [excludeWords, setExcludeWords] = useState('')
  const [excludeSellers, setExcludeSellers] = useState(initialExcludeSellers.join(', '))
  const sources = useQuery({ queryKey: ['sources'], queryFn: () => api.sources({ enabled: true }) })
  const eligible = (sources.data ?? []).filter((source) => source.kind !== 'real_estate')

  useEffect(() => {
    if (!open) return
    setWatchQuery(initialQuery)
    setSelected(null)
    setExcludeSellers(initialExcludeSellers.join(', '))
  }, [open, initialQuery, initialExcludeSellers])

  const create = useMutation({
    mutationFn: () => api.createWatch({
      type: 'search',
      name: watchQuery,
      query: watchQuery,
      source_ids: selected ?? eligible.map((source) => source.id),
      criteria: { ...(initialMinPrice ? { min_price_eur: Number(initialMinPrice) } : {}), ...(initialMaxPrice ? { max_price_eur: Number(initialMaxPrice) } : {}), exclude_words: excludeWords.split(',').map((word) => word.trim()).filter(Boolean), exclude_sellers: excludeSellers.split(',').map((seller) => seller.trim()).filter(Boolean) },
      check_interval_minutes: Number(interval),
    }),
    onSuccess: onCreated,
  })

  const allSelected = eligible.length > 0 && (selected === null || selected.length === eligible.length)
  return (
    <Modal open={open} onClose={onClose} title="Track a search">
      <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); create.mutate() }}>
        <p className="text-sm muted">PriceWatch will rerun this query on each selected source and alert only for matching model/spec variants.</p>
        <label className="block space-y-1.5"><span className="text-sm font-medium">Query</span><Input value={watchQuery} onChange={(event) => setWatchQuery(event.target.value)} required /></label>
        <label className="block space-y-1.5"><span className="text-sm font-medium">Check every</span><Select value={interval} onChange={(event) => setInterval(event.target.value)}><option value="30">30 minutes</option><option value="60">Hour</option><option value="360">6 hours</option><option value="1440">Day</option></Select></label>
        <div className="grid grid-cols-2 gap-3"><label className="space-y-1.5"><span className="text-sm font-medium">Exclude words</span><Input value={excludeWords} onChange={(event) => setExcludeWords(event.target.value)} placeholder="broken, parts" /></label><label className="space-y-1.5"><span className="text-sm font-medium">Exclude sellers</span><Input value={excludeSellers} onChange={(event) => setExcludeSellers(event.target.value)} placeholder="seller name" /></label></div>
        <fieldset className="space-y-2"><legend className="mb-2 text-sm font-medium">Sources</legend>
          <Checkbox checked={allSelected} onChange={(checked) => setSelected(checked ? null : [])} label="All enabled product sources" />
          <div className="grid grid-cols-2 gap-2 rounded-lg border border-[var(--border)] p-3">
            {eligible.map((source) => <Checkbox key={source.id} checked={selected === null || selected.includes(source.id)} onChange={(checked) => setSelected((current) => { const base = current ?? eligible.map((item) => item.id); return checked ? [...new Set([...base, source.id])] : base.filter((id) => id !== source.id) })} label={source.name} />)}
          </div>
        </fieldset>
        {create.error && <p className="text-sm text-[var(--color-up)]">{create.error.message}</p>}
        <div className="flex justify-end gap-2"><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button><Button type="submit" variant="primary" loading={create.isPending} disabled={!watchQuery.trim() || !eligible.length || selected?.length === 0}>Create saved search</Button></div>
      </form>
    </Modal>
  )
}
