import { appUrl } from '@/lib/paths'
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { BellPlus, BrainCircuit, Link2, Radio, RotateCcw, Search, X } from 'lucide-react'
import { GettingStarted, SEARCH_INPUT_ID } from '@/components/GettingStarted'
import { HomeOverview } from '@/components/HomeOverview'
import { CardSkeleton, ResultCard } from '@/components/ResultCard'
import { PageHeader } from '@/components/Layout'
import { WatchModal } from '@/components/WatchModal'
import { ChoiceChips, SourcePicker, toggled } from '@/components/SourcePicker'
import type { PickerSource } from '@/components/SourcePicker'
import {
  Button,
  Checkbox,
  EmptyState,
  ErrorNote,
  Input,
  Modal,
  Select,
  SourceChip,
  useToast,
} from '@/components/ui'
import { api, streamSearch } from '@/lib/api'
import type { SearchResult, SourceHealth } from '@/lib/api'
import { currencySymbol, daysSince, typedToBase } from '@/lib/format'
import { useRouter } from '@/lib/router'

type QueryProgress = {
  status: 'connecting' | 'active' | 'complete'
  label: string
  detail?: string
  method?: 'ai' | 'rules'
}

type Kind = '' | 'offer' | 'secondhand'
type Sort = 'match' | 'price_asc' | 'price_desc' | 'posted'
type Submitted = {
  query: string
  kind: Kind
  condition: string
  minPrice: string
  maxPrice: string
  stores: string[]
}

const KIND_OPTIONS: { value: Kind; label: string }[] = [
  { value: '', label: 'All' },
  { value: 'offer', label: 'New' },
  { value: 'secondhand', label: 'Second-hand' },
]
const SOURCE_GROUPS: Record<string, string> = {
  retailer: 'Shops',
  aggregator: 'Price comparison',
  marketplace: 'Second-hand',
}
const GROUP_ORDER = Object.keys(SOURCE_GROUPS)

/** Enabled stores live search can reach, narrowed to the chosen result type. */
function searchableSources(sources: SourceHealth[] | undefined, kind: Kind): SourceHealth[] {
  return (sources ?? [])
    .filter((source) => source.enabled && source.kind in SOURCE_GROUPS)
    .filter((source) =>
      kind === 'secondhand'
        ? source.kind === 'marketplace'
        : kind === 'offer'
          ? source.kind !== 'marketplace'
          : true,
    )
    .sort((a, b) => GROUP_ORDER.indexOf(a.kind) - GROUP_ORDER.indexOf(b.kind) || a.name.localeCompare(b.name))
}

const byPrice = (a: SearchResult, b: SearchResult) => (a.price_eur ?? Infinity) - (b.price_eur ?? Infinity)
const SORTERS: Record<Sort, (a: SearchResult, b: SearchResult) => number> = {
  match: (a, b) => b.relevance_score - a.relevance_score || byPrice(a, b),
  price_asc: byPrice,
  price_desc: (a, b) => (b.price_eur ?? -Infinity) - (a.price_eur ?? -Infinity),
  posted: (a, b) => daysSince(a.posted_at) - daysSince(b.posted_at) || byPrice(a, b),
}

type SourceProgress = Record<
  string,
  { status: 'searching' | 'done' | 'error'; count: number; error?: string }
>

export function SearchPage() {
  const [draft, setDraft] = useState(() => new URLSearchParams(location.search).get('q') ?? '')
  const [kind, setKind] = useState<Kind>('')
  const [condition, setCondition] = useState('')
  const [maxPrice, setMaxPrice] = useState('')
  const [minPrice, setMinPrice] = useState('')
  const [stores, setStores] = useState<string[]>([])
  const [sort, setSort] = useState<Sort>('match')
  const [inStock, setInStock] = useState(false)
  const [postedWithin, setPostedWithin] = useState('')
  const [submitted, setSubmitted] = useState<Submitted | null>(() =>
    draft ? { query: draft, kind: '', condition: '', minPrice: '', maxPrice: '', stores: [] } : null,
  )
  const [results, setResults] = useState<SearchResult[]>([])
  const [pending, setPending] = useState(false)
  const [searched, setSearched] = useState(false)
  const [searchError, setSearchError] = useState('')
  const [queryProgress, setQueryProgress] = useState<QueryProgress>({
    status: 'connecting',
    label: 'Connecting to search…',
  })
  const [sourceProgress, setSourceProgress] = useState<SourceProgress>({})
  const [trackSeed, setTrackSeed] = useState<string | null>(null)
  const [trackUrl, setTrackUrl] = useState(false)
  const [hiddenSellers, setHiddenSellers] = useState<string[]>([])
  const toast = useToast()
  const { navigate } = useRouter()
  const sources = useQuery({ queryKey: ['sources-health'], queryFn: api.sourcesHealth })
  const hasNoStores = sources.data?.length === 0
  const searchable = useMemo(() => searchableSources(sources.data, kind), [sources.data, kind])
  const chosen = useMemo(
    () => stores.filter((slug) => searchable.some((source) => source.slug === slug)),
    [stores, searchable],
  )
  const submit = () =>
    setSubmitted({ query: draft.trim(), kind, condition, minPrice, maxPrice, stores: chosen })

  useEffect(() => {
    if (!submitted) return
    setResults([])
    setPending(true)
    setSearched(true)
    setSearchError('')
    setQueryProgress({ status: 'connecting', label: 'Connecting to search…' })
    setSourceProgress({})
    history.replaceState({}, '', appUrl(`/?q=${encodeURIComponent(submitted.query)}`))
    return streamSearch(
      {
        q: submitted.query,
        kind: submitted.kind || undefined,
        condition: submitted.condition || undefined,
        sources: submitted.stores.length ? submitted.stores.join(',') : undefined,
        min_price: typedToBase(submitted.minPrice),
        max_price: typedToBase(submitted.maxPrice),
      },
      (event) => {
        if (event.type === 'progress' && event.stage === 'query') {
          setQueryProgress({
            status: event.status,
            label: event.label,
            detail: event.detail,
            method: event.method,
          })
        }
        if (event.type === 'start') {
          setSourceProgress(
            Object.fromEntries(event.sources.map((source) => [source, { status: 'searching', count: 0 }])),
          )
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

  // Store chips, stock and freshness narrow the results already found, without searching again.
  const sorted = useMemo(
    () =>
      results
        .filter((result) => !result.seller || !hiddenSellers.includes(result.seller))
        .filter((result) => !chosen.length || chosen.includes(result.source_slug))
        .filter((result) => !inStock || result.in_stock !== false)
        .filter((result) => !postedWithin || daysSince(result.posted_at) <= Number(postedWithin))
        .sort(SORTERS[sort]),
    [results, hiddenSellers, chosen, inStock, postedWithin, sort],
  )
  const searchedStores = new Set(Object.keys(sourceProgress))
  const notSearched =
    searched && !pending ? chosen.filter((slug) => searchedStores.size && !searchedStores.has(slug)) : []
  const counts = useMemo(() => {
    const out: Record<string, number> = {}
    for (const result of results) out[result.source_slug] = (out[result.source_slug] ?? 0) + 1
    return out
  }, [results])
  const pickerSources: PickerSource[] = searchable.map((source) => {
    const progress = sourceProgress[source.slug]
    return {
      key: source.slug,
      name: source.name,
      group: SOURCE_GROUPS[source.kind],
      count: progress && progress.status !== 'searching' ? (counts[source.slug] ?? 0) : null,
      warn:
        progress?.status === 'error'
          ? `Search failed: ${progress.error ?? 'unknown error'}`
          : source.needs_attention
            ? 'This store needs attention on the Sources page'
            : undefined,
    }
  })
  const hasPosted = results.some((result) => result.posted_at)
  const narrowed = !!(chosen.length || inStock || postedWithin || hiddenSellers.length)
  const clearNarrowing = () => {
    setStores([])
    setInStock(false)
    setPostedWithin('')
    setHiddenSellers([])
  }

  return (
    <>
      <PageHeader
        title="Find the right price"
        description="Search enabled shops and marketplaces at once. Exact model and capacity variants are enforced."
        actions={
          <>
            <Button onClick={() => setTrackUrl(true)}>
              <Link2 size={15} /> Track URL
            </Button>
            {searched && submitted && (
              <Button onClick={() => setTrackSeed(submitted.query)}>
                <BellPlus size={15} /> Track this search
              </Button>
            )}
          </>
        }
      />
      <GettingStarted />
      {hasNoStores && (
        <EmptyState
          icon={<Radio size={24} />}
          title="No stores yet"
          description="Install a source pack or add your first store."
          action={
            <Button variant="primary" onClick={() => navigate('/sources')}>
              Go to Sources
            </Button>
          }
        />
      )}
      {!hasNoStores && (
        <form
          className="surface mb-6 space-y-3 p-3"
          onSubmit={(event) => {
            event.preventDefault()
            submit()
          }}
        >
          <div className="grid grid-cols-[minmax(0,1fr)_auto] gap-2">
            <div className="relative">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 faint" size={17} />
              <Input
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                id={SEARCH_INPUT_ID}
                aria-label="Search products"
                placeholder="iPhone 15 Pro, ThinkPad T14…"
                className="pl-10"
                autoFocus
              />
            </div>
            <Button type="submit" variant="primary" disabled={!draft.trim()}>
              <Search size={15} /> Search
            </Button>
          </div>
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
            <ChoiceChips label="Type" options={KIND_OPTIONS} value={kind} onChange={setKind} />
            <div className="grid w-full grid-cols-2 gap-2 sm:w-auto sm:grid-cols-[minmax(0,9rem)_minmax(0,6.5rem)_minmax(0,6.5rem)]">
              <div className="col-span-2 sm:col-span-1">
                <Select
                  value={condition}
                  onChange={(event) => setCondition(event.target.value)}
                  aria-label="Condition"
                >
                  <option value="">Any condition</option>
                  <option value="new">New</option>
                  <option value="used">Used</option>
                  <option value="refurbished">Refurbished</option>
                </Select>
              </div>
              <Input
                value={minPrice}
                onChange={(event) => setMinPrice(event.target.value)}
                type="number"
                min="0"
                placeholder={`Min ${currencySymbol()}`}
                className="min-w-0"
                aria-label="Minimum price"
              />
              <Input
                value={maxPrice}
                onChange={(event) => setMaxPrice(event.target.value)}
                type="number"
                min="0"
                placeholder={`Max ${currencySymbol()}`}
                className="min-w-0"
                aria-label="Maximum price"
              />
            </div>
          </div>
          <SourcePicker
            label="Stores to search"
            loading={sources.isPending}
            sources={pickerSources}
            selected={chosen}
            onToggle={(slug) => setStores((current) => toggled(current, slug))}
            onClear={() => setStores([])}
          />
          {notSearched.length > 0 && (
            <p className="flex flex-wrap items-center gap-2 text-xs muted">
              {notSearched.length === 1 ? 'One chosen store was' : `${notSearched.length} chosen stores were`}{' '}
              not part of the last search.
              <Button type="submit" size="sm" variant="secondary">
                <RotateCcw size={13} /> Search again
              </Button>
            </p>
          )}
        </form>
      )}

      {pending && (
        <SearchProgressPanel
          query={queryProgress}
          sources={sourceProgress}
          sourceNames={new Map(sources.data?.map((source) => [source.slug, source.name]))}
          resultCount={results.length}
        />
      )}
      {!searched && !hasNoStores && <HomeOverview />}
      {searchError && <ErrorNote error={searchError} />}
      {searched && results.length > 0 && (
        <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-2" aria-label="Result filters">
          <p className="text-sm font-medium tnum" aria-live="polite">
            {sorted.length} of {results.length} {results.length === 1 ? 'result' : 'results'}
          </p>
          <Select
            value={sort}
            onChange={(event) => setSort(event.target.value as Sort)}
            aria-label="Sort results"
            className="h-8 w-auto text-[13px]"
          >
            <option value="match">Best match</option>
            <option value="price_asc">Price, low to high</option>
            <option value="price_desc">Price, high to low</option>
            {hasPosted && <option value="posted">Newest published</option>}
          </Select>
          {hasPosted && (
            <Select
              value={postedWithin}
              onChange={(event) => setPostedWithin(event.target.value)}
              aria-label="Published within"
              className="h-8 w-auto text-[13px]"
            >
              <option value="">Published any time</option>
              <option value="1">Published today</option>
              <option value="3">Last 3 days</option>
              <option value="7">Last 7 days</option>
              <option value="30">Last 30 days</option>
            </Select>
          )}
          <Checkbox checked={inStock} onChange={setInStock} label="In stock only" />
          {hiddenSellers.map((seller) => (
            <button
              key={seller}
              type="button"
              className="inline-flex h-7 items-center gap-1 rounded-full border border-[var(--border)] px-2.5 text-xs muted hover:border-[var(--border-strong)] hover:text-[var(--text)]"
              onClick={() => setHiddenSellers((current) => current.filter((name) => name !== seller))}
              aria-label={`Show results from ${seller} again`}
            >
              Hidden: {seller} <X size={12} />
            </button>
          ))}
          {narrowed && (
            <Button size="sm" variant="ghost" onClick={clearNarrowing}>
              Clear filters
            </Button>
          )}
        </div>
      )}
      {searched && !pending && !searchError && !sorted.length && (
        <EmptyState
          title="No matches found"
          description={
            results.length
              ? 'The filters above hide every result. Clear them to see all.'
              : 'Try a shorter product name or loosen the price filter.'
          }
          action={
            results.length && narrowed ? <Button onClick={clearNarrowing}>Clear filters</Button> : undefined
          }
        />
      )}
      <div className="grid gap-2">
        {sorted.map((result) => (
          <ResultCard
            key={`${result.source_slug}:${result.id ?? result.url}`}
            result={result}
            onTrack={() => setTrackSeed(submitted?.query || result.title)}
            onHideSeller={(seller) => {
              setHiddenSellers((current) => (current.includes(seller) ? current : [...current, seller]))
              toast(`Hidden results from ${seller}`)
            }}
          />
        ))}
        {pending && !sorted.length && Array.from({ length: 4 }, (_, index) => <CardSkeleton key={index} />)}
      </div>
      <WatchModal
        open={trackSeed !== null}
        onClose={() => setTrackSeed(null)}
        initial={{
          type: 'search',
          query: trackSeed ?? submitted?.query ?? draft,
          criteria: {
            ...(submitted?.minPrice ? { min_price_eur: typedToBase(submitted.minPrice) } : {}),
            ...(submitted?.maxPrice ? { max_price_eur: typedToBase(submitted.maxPrice) } : {}),
            ...(submitted?.condition ? { condition: submitted.condition } : {}),
            exclude_sellers: hiddenSellers,
          },
          source_ids: sources.data
            ?.filter((source) => chosen.includes(source.slug))
            .map((source) => source.id),
        }}
      />
      <TrackUrlModal
        open={trackUrl}
        onClose={() => setTrackUrl(false)}
        onTracked={(result) => {
          setTrackUrl(false)
          toast(result.created ? 'Watch created' : 'Existing watch updated')
          navigate(result.product_id ? `/product/${result.product_id}` : '/watches')
        }}
      />
    </>
  )
}

function SearchProgressPanel({
  query,
  sources,
  sourceNames,
  resultCount,
}: {
  query: QueryProgress
  sources: SourceProgress
  sourceNames: Map<string, string>
  resultCount: number
}) {
  const entries = Object.entries(sources)
  const finished = entries.filter(([, source]) => source.status !== 'searching').length
  const total = entries.length
  const percent = total ? Math.round((finished / total) * 100) : query.status === 'complete' ? 8 : 3

  return (
    <section className="surface mb-4 overflow-hidden" aria-live="polite" aria-label="Search progress">
      <div className="h-1 bg-[var(--bg-subtle)]">
        <div
          className="h-full w-full origin-left bg-[var(--cool)] transition-transform duration-500"
          style={{ transform: `scaleX(${percent / 100})` }}
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
        />
      </div>
      <div className="p-4">
        <div className="flex items-start gap-3">
          <span className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-[6px] bg-[var(--cool-soft)] text-[var(--cool)]">
            <BrainCircuit size={17} />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-medium">{query.label}</p>
              {query.method && (
                <span className="rounded-full bg-[var(--bg-subtle)] px-2 py-0.5 text-[11px] muted">
                  {query.method === 'ai' ? 'Local AI' : 'Rule-based fallback'}
                </span>
              )}
            </div>
            {query.detail && <p className="mt-0.5 text-xs muted">{query.detail}</p>}
          </div>
          <span className="shrink-0 text-xs tnum muted">
            {total ? `${finished}/${total} sources` : 'Preparing'}
          </span>
        </div>

        {!!entries.length && (
          <div className="mt-4 border-t border-[var(--border)] pt-3">
            <div className="mb-2 flex items-center justify-between text-xs muted">
              <span>Sources are searched in parallel</span>
              <span className="tnum">
                {resultCount} {resultCount === 1 ? 'match' : 'matches'} found
              </span>
            </div>
            <div className="flex flex-wrap gap-2">
              {entries.map(([slug, source]) => (
                <SourceChip
                  key={slug}
                  label={sourceNames.get(slug) ?? slug}
                  status={source.status}
                  error={source.error}
                  detail={
                    source.status === 'searching' ? null : source.status === 'error' ? 'failed' : source.count
                  }
                />
              ))}
            </div>
          </div>
        )}
      </div>
    </section>
  )
}

function TrackUrlModal({
  open,
  onClose,
  onTracked,
}: {
  open: boolean
  onClose: () => void
  onTracked: (result: import('@/lib/api').TrackUrlResult) => void
}) {
  const [url, setUrl] = useState('')
  const [notifyOn, setNotifyOn] = useState('any_drop')
  const [target, setTarget] = useState('')
  const [threshold, setThreshold] = useState('5')
  const track = useMutation({
    mutationFn: () =>
      api.trackUrl({
        url,
        notify_on: notifyOn,
        target_price_eur: typedToBase(target),
        drop_threshold_pct: Number(threshold),
        check_interval_minutes: 240,
      }),
    onSuccess: onTracked,
  })
  useEffect(() => {
    if (!open) setUrl('')
  }, [open])
  return (
    <Modal open={open} onClose={onClose} title="Track a URL">
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          track.mutate()
        }}
      >
        <p className="text-sm muted">
          Paste a product or listing URL from any configured source. Dropkeep will identify, save, and
          schedule it.
        </p>
        <label className="block space-y-1.5">
          <span className="text-sm font-medium">Product or listing URL</span>
          <Input
            type="url"
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            placeholder="https://…"
            autoFocus
            required
          />
        </label>
        <div className="grid grid-cols-2 gap-3">
          <label className="space-y-1.5">
            <span className="text-sm font-medium">Notify when</span>
            <Select value={notifyOn} onChange={(event) => setNotifyOn(event.target.value)}>
              <option value="any_drop">Price drops</option>
              <option value="below_target">Below target</option>
              <option value="restock">Back in stock</option>
            </Select>
          </label>
          <label className="space-y-1.5">
            <span className="text-sm font-medium">Target ({currencySymbol()})</span>
            <Input
              type="number"
              min="0"
              value={target}
              onChange={(event) => setTarget(event.target.value)}
              required={notifyOn === 'below_target'}
            />
          </label>
        </div>
        <label className="block space-y-1.5">
          <span className="text-sm font-medium">Minimum drop (%)</span>
          <Input
            type="number"
            min="0"
            max="100"
            value={threshold}
            onChange={(event) => setThreshold(event.target.value)}
          />
        </label>
        {track.error && <ErrorNote error={track.error} />}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={track.isPending} disabled={!url.trim()}>
            Inspect and track
          </Button>
        </div>
      </form>
    </Modal>
  )
}
