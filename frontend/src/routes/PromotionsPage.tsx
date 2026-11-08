import { memo, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BellPlus,
  BookOpen,
  CircleAlert,
  CreditCard,
  FileText,
  LayoutGrid,
  Package,
  RefreshCw,
  Repeat,
  Search,
  Tag,
  TrendingDown,
  X,
} from 'lucide-react'
import { PageHeader } from '@/components/Layout'
import { CATEGORY_ICONS, PromoWatchModal } from '@/components/PromoWatchModal'
import { Button, EmptyState, ErrorNote, Input, SegmentedControl, Select, Skeleton, Toggle, useToast } from '@/components/ui'
import { Chip } from '@/components/watchParts'
import { api } from '@/lib/api'
import type { Brochure, PriceInsight, PromoFacets, PromoStore, Promotion } from '@/lib/api'
import { AddToListButton } from '@/components/AddToList'
import { PromoActivityPanel } from '@/components/PromoActivity'
import { ago, cn, daysUntil, localDate, money, num, parseApiDate } from '@/lib/format'
import { useDebounced } from '@/lib/hooks'

const PAGE = 48

type Tab = 'offers' | 'brochures'
type When = 'now' | 'upcoming'
type Sort = 'discount' | 'price' | 'ending' | 'newest'

// Per-viewer conveniences only; the page works the same without storage.
function usePersisted<T>(key: string, initial: T) {
  const [value, setValue] = useState<T>(() => {
    try {
      const raw = localStorage.getItem(`pricewatch.promos.${key}`)
      return raw ? (JSON.parse(raw) as T) : initial
    } catch {
      return initial
    }
  })
  useEffect(() => {
    try {
      localStorage.setItem(`pricewatch.promos.${key}`, JSON.stringify(value))
    } catch {
      /* storage unavailable */
    }
  }, [key, value])
  return [value, setValue] as const
}

// ---------------------------------------------------------------- dates
const dayFormat = new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric', month: 'short' })
const shortFormat = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' })

function validity(from: string | null, to: string | null): { text: string; tone: 'accent' | 'warn' | 'plain' } | null {
  if (from && daysUntil(from) > 0) {
    return { text: `From ${dayFormat.format(localDate(from))}`, tone: 'accent' }
  }
  if (!to) return null
  const left = daysUntil(to)
  if (left <= 0) return { text: 'Last day today', tone: 'warn' }
  if (left === 1) return { text: 'Ends tomorrow', tone: 'warn' }
  return { text: `Until ${dayFormat.format(localDate(to))}`, tone: 'plain' }
}

function dateRange(from: string | null, to: string | null): string {
  if (from && to) return `${shortFormat.format(localDate(from))} – ${shortFormat.format(localDate(to))}`
  if (to) return `Until ${shortFormat.format(localDate(to))}`
  if (from) return `From ${shortFormat.format(localDate(from))}`
  return 'Current'
}

// ---------------------------------------------------------------- page
export function PromotionsPage() {
  const toast = useToast()
  const queryClient = useQueryClient()
  const searchRef = useRef<HTMLInputElement>(null)

  const [tab, setTab] = usePersisted<Tab>('tab', 'offers')
  const [stores, setStores] = usePersisted<string[]>('stores', [])
  const [sort, setSort] = usePersisted<Sort>('sort', 'discount')
  const [hideCardOnly, setHideCardOnly] = usePersisted('hideCardOnly', false)
  const [category, setCategory] = useState('')
  const [when, setWhen] = useState<When>('now')
  const [minDiscount, setMinDiscount] = useState('')
  const [draft, setDraft] = useState('')
  const [alertOpen, setAlertOpen] = useState(false)
  const q = useDebounced(draft.trim(), 300)

  // "/" jumps to search, like most catalogue sites.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (event.key !== '/' || target?.closest('input, textarea, select, [contenteditable]')) return
      event.preventDefault()
      searchRef.current?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const filters = useMemo(
    () => ({
      q: q || undefined,
      category: category || undefined,
      chains: stores,
      when,
      min_discount: minDiscount || undefined,
      hide_card_only: hideCardOnly || undefined,
    }),
    [q, category, stores, when, minDiscount, hideCardOnly],
  )

  const facets = useQuery({
    queryKey: ['promo-facets', filters],
    queryFn: () => api.promotionFacets(filters),
    placeholderData: keepPreviousData,
    refetchInterval: (query) => (query.state.data?.refreshing ? 4000 : false),
  })
  const refreshing = !!facets.data?.refreshing

  const offers = useInfiniteQuery({
    queryKey: ['promotions', filters, sort],
    queryFn: ({ pageParam }) => api.promotions({ ...filters, sort, limit: PAGE, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((n, page) => n + page.items.length, 0)
      return loaded < last.total ? loaded : undefined
    },
    placeholderData: keepPreviousData,
    enabled: tab === 'offers',
    // While a refresh runs, stores land one by one; show them as they arrive.
    refetchInterval: refreshing ? 8000 : false,
  })

  const brochures = useQuery({
    queryKey: ['brochures', stores],
    queryFn: () => api.brochures({ chains: stores }),
    enabled: tab === 'brochures',
    placeholderData: keepPreviousData,
    refetchInterval: refreshing ? 8000 : false,
  })

  const wasRefreshing = useRef(false)
  useEffect(() => {
    if (wasRefreshing.current && !refreshing) {
      void queryClient.invalidateQueries({ queryKey: ['promotions'] })
      void queryClient.invalidateQueries({ queryKey: ['brochures'] })
      toast('Promotions updated')
    }
    wasRefreshing.current = refreshing
  }, [refreshing, queryClient, toast])

  // Live progress: which stores are being pulled, brochure reading, AI calls.
  // Polls fast while anything runs (scheduled runs too), slowly otherwise.
  const activity = useQuery({
    queryKey: ['promo-activity'],
    queryFn: api.promotionActivity,
    refetchInterval: (query) => (query.state.data?.active || refreshing ? 1500 : 15000),
  })
  const busy = !!activity.data?.active
  const [dismissed, setDismissed] = useState<string | null>(null)
  const lastEvent = activity.data?.events[0]?.at
  const recent = !!lastEvent && Date.now() - parseApiDate(lastEvent).getTime() < 5 * 60_000
  const showActivity = !!activity.data && (busy || (recent && dismissed !== lastEvent))

  // Brochure products land after the stores finish; reload when the work stops.
  const wasBusy = useRef(false)
  useEffect(() => {
    if (wasBusy.current && !busy) {
      void queryClient.invalidateQueries({ queryKey: ['promotions'] })
      void queryClient.invalidateQueries({ queryKey: ['promo-facets'] })
    }
    wasBusy.current = busy
  }, [busy, queryClient])

  const refresh = useMutation({
    mutationFn: api.refreshPromotions,
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ['promo-activity'] })
      if (!result.sources.length) toast('No store sources are enabled', 'error')
      else if (result.already_running) toast('A refresh is already running')
      else toast(`Checking ${result.sources.length} stores for new offers…`)
      void queryClient.invalidateQueries({ queryKey: ['promo-facets'] })
    },
    onError: (error) => toast(error instanceof Error ? error.message : 'Refresh failed', 'error'),
  })

  const items = useMemo(() => offers.data?.pages.flatMap((page) => page.items) ?? [], [offers.data])
  const total = offers.data?.pages[0]?.total ?? 0
  const storeMap = useMemo(
    () => Object.fromEntries((facets.data?.stores ?? []).map((store) => [store.slug, store])),
    [facets.data?.stores],
  )
  const hasFilters = !!(q || category || stores.length || minDiscount || hideCardOnly || when !== 'now')
  const clearFilters = () => {
    setDraft('')
    setCategory('')
    setStores([])
    setMinDiscount('')
    setHideCardOnly(false)
    setWhen('now')
  }
  const toggleStore = (slug: string) =>
    setStores((current) => (current.includes(slug) ? current.filter((s) => s !== slug) : [...current, slug]))

  const neverCollected = facets.data && !facets.data.last_updated && !refreshing

  return (
    <>
      <PageHeader
        title="Promotions"
        description="This week's offers and brochures from supermarkets, DIY and home stores."
        actions={
          <>
            {facets.data?.last_updated && !refreshing && (
              <span className="text-xs faint">Updated {ago(facets.data.last_updated)}</span>
            )}
            <Button onClick={() => refresh.mutate()} loading={refresh.isPending || refreshing}>
              {!(refresh.isPending || refreshing) && <RefreshCw size={15} />}
              {refreshing ? 'Checking stores…' : 'Refresh'}
            </Button>
          </>
        }
      />

      {facets.error && <ErrorNote error={facets.error} />}

      {showActivity && activity.data && (
        <div className="mb-4">
          <PromoActivityPanel data={activity.data} onDismiss={() => setDismissed(lastEvent ?? null)} />
        </div>
      )}

      <div className="space-y-3">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <div className="relative flex-1">
            <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 faint" />
            <Input
              ref={searchRef}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder={tab === 'offers' ? 'Search offers — coffee, drill…  (-word leaves it out)' : 'Search is for offers; brochures are listed by store'}
              disabled={tab === 'brochures'}
              className="pl-9 pr-9"
              aria-label="Search promotions"
            />
            {draft && (
              <button
                type="button"
                onClick={() => setDraft('')}
                className="absolute right-2 top-1/2 grid h-6 w-6 -translate-y-1/2 place-items-center rounded faint hover:text-[var(--text)]"
                aria-label="Clear search"
              >
                <X size={14} />
              </button>
            )}
          </div>
          <SegmentedControl<Tab>
            value={tab}
            onChange={setTab}
            options={[
              { value: 'offers', label: 'Offers' },
              { value: 'brochures', label: 'Brochures' },
            ]}
          />
        </div>

        {tab === 'offers' && (
          <CategoryChips facets={facets.data} value={category} onChange={setCategory} />
        )}
        <StoreChips
          facets={facets.data}
          selected={stores}
          onToggle={toggleStore}
          onClear={() => setStores([])}
          brochuresOnly={tab === 'brochures'}
        />
      </div>

      {tab === 'offers' ? (
        <section className="mt-5" aria-label="Offers">
          <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-2">
            <p className="text-sm">
              <strong className="tnum">{num(total)}</strong>{' '}
              <span className="muted">{total === 1 ? 'offer' : 'offers'}</span>
              {offers.isPlaceholderData && <span className="ml-2 text-xs faint">Updating…</span>}
            </p>
            {hasFilters && (
              <button type="button" onClick={clearFilters} className="text-xs font-medium text-[var(--accent)] hover:underline">
                Clear filters
              </button>
            )}
            <Button size="sm" onClick={() => setAlertOpen(true)} title="Get these offers in Telegram on a schedule">
              <BellPlus size={14} /> Alert me
            </Button>
            <div className="ml-auto flex flex-wrap items-center gap-2">
              <SegmentedControl<When>
                value={when}
                onChange={setWhen}
                options={[
                  { value: 'now', label: 'On now' },
                  { value: 'upcoming', label: 'Coming soon' },
                ]}
              />
              <Select value={minDiscount} onChange={(event) => setMinDiscount(event.target.value)} aria-label="Minimum discount" className="h-8 text-[13px]">
                <option value="">Any discount</option>
                <option value="20">20% off or more</option>
                <option value="30">30% off or more</option>
                <option value="50">50% off or more</option>
              </Select>
              <Select value={sort} onChange={(event) => setSort(event.target.value as Sort)} aria-label="Sort offers" className="h-8 text-[13px]">
                <option value="discount">Biggest discount</option>
                <option value="price">Lowest price</option>
                <option value="ending">Ending soon</option>
                <option value="newest">Newest</option>
              </Select>
              <label className="flex items-center gap-2 text-[13px] muted">
                <Toggle checked={hideCardOnly} onChange={setHideCardOnly} label="Hide card-only prices" />
                <span>Hide card-only</span>
              </label>
            </div>
          </div>

          {offers.error && <ErrorNote error={offers.error} />}
          {offers.isPending && <GridSkeleton />}
          {!offers.isPending && !items.length && (
            neverCollected ? (
              <EmptyState
                icon={<Tag size={24} />}
                title="No promotions collected yet"
                description="Collect this week's offers and brochures from the stores PriceWatch knows about. It takes a minute or two."
                action={<Button variant="primary" onClick={() => refresh.mutate()} loading={refresh.isPending}>Collect offers</Button>}
              />
            ) : refreshing ? (
              <EmptyState icon={<RefreshCw size={24} className="animate-spin" />} title="Checking stores…" description="Offers appear here as each store finishes." />
            ) : (
              <EmptyState
                icon={<Search size={24} />}
                title="No offers match"
                description={when === 'upcoming' ? 'No upcoming offers have been announced for this selection yet.' : 'Try another category or store, or clear the filters.'}
                action={hasFilters ? <Button onClick={clearFilters}>Clear filters</Button> : undefined}
              />
            )
          )}
          {!!items.length && (
            <div className={cn('grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 transition-opacity', offers.isPlaceholderData && 'opacity-60')}>
              {items.map((item) => <PromoCard key={item.id} item={item} store={storeMap[item.chain]} />)}
            </div>
          )}
          {offers.hasNextPage && (
            <div className="mt-6 flex justify-center">
              <Button onClick={() => void offers.fetchNextPage()} loading={offers.isFetchingNextPage}>
                Show more ({num(total - items.length)} left)
              </Button>
            </div>
          )}
        </section>
      ) : (
        <BrochureSection
          brochures={brochures.data}
          pending={brochures.isPending}
          error={brochures.error}
          storeMap={storeMap}
          emptyAction={
            neverCollected ? (
              <Button variant="primary" onClick={() => refresh.mutate()} loading={refresh.isPending}>Collect brochures</Button>
            ) : stores.length ? (
              <Button onClick={() => setStores([])}>Show all stores</Button>
            ) : undefined
          }
        />
      )}

      <PromoWatchModal
        open={alertOpen}
        onClose={() => setAlertOpen(false)}
        initial={{
          ...splitSearch(q),
          chains: stores,
          categories: category ? [category] : [],
          min_discount: minDiscount ? Number(minDiscount) : null,
          hide_card_only: hideCardOnly,
        }}
      />
    </>
  )
}

/** Search text → alert keywords: "-word" terms become exclusions. */
function splitSearch(q: string): { keywords: string[]; exclude: string[] } {
  const terms = q.trim().split(/\s+/).filter(Boolean)
  const include = terms.filter((t) => !t.startsWith('-'))
  const exclude = terms.filter((t) => t.startsWith('-')).map((t) => t.slice(1)).filter(Boolean)
  return { keywords: include.length ? [include.join(' ')] : [], exclude }
}

const INSIGHT_STYLE: Record<PriceInsight['kind'], { icon: typeof Repeat; className: string; hint: string }> = {
  best: { icon: TrendingDown, className: 'font-medium text-down', hint: 'Cheaper than any earlier promotion of this product at this store.' },
  same: { icon: Repeat, className: 'faint', hint: 'This store has offered the same price before; it comes around regularly.' },
  worse: { icon: CircleAlert, className: 'font-medium text-amber-600 dark:text-amber-400', hint: 'This store sold it cheaper in an earlier promotion.' },
  inflated: { icon: CircleAlert, className: 'font-medium text-amber-600 dark:text-amber-400', hint: 'The “was” price is higher than in earlier promotions, so the discount looks bigger than it is.' },
}

function InsightNote({ insight }: { insight: PriceInsight }) {
  const style = INSIGHT_STYLE[insight.kind]
  const Icon = style.icon
  return (
    <p className={cn('mt-1 flex items-start gap-1 text-xs leading-snug', style.className)} title={style.hint}>
      <Icon size={12} className="mt-px shrink-0" aria-hidden />
      <span>{insight.label}</span>
    </p>
  )
}

// ---------------------------------------------------------------- filters
const ChipRow = ({ label, children }: { label: string; children: ReactNode }) => (
  <div role="group" aria-label={label} className="-mx-4 flex gap-2 overflow-x-auto px-4 pb-1 sm:mx-0 sm:flex-wrap sm:overflow-visible sm:px-0 sm:pb-0">
    {children}
  </div>
)

function CategoryChips({ facets, value, onChange }: { facets?: PromoFacets; value: string; onChange: (value: string) => void }) {
  if (!facets) return <Skeleton className="h-8 w-full max-w-2xl" />
  const total = facets.categories.reduce((n, c) => n + c.count, 0)
  // Hide empty buckets (but never the selected one) so the row stays short.
  const visible = facets.categories.filter((c) => c.count > 0 || c.key === value)
  return (
    <ChipRow label="Category">
      <Chip className="h-8 shrink-0 px-3 text-[13px]" active={!value} onClick={() => onChange('')}>
        <LayoutGrid size={14} /> All <span className="tnum opacity-70">{num(total)}</span>
      </Chip>
      {visible.map((category) => {
        const Icon = CATEGORY_ICONS[category.key] ?? Package
        return (
          <Chip className="h-8 shrink-0 px-3 text-[13px]" key={category.key} active={value === category.key} onClick={() => onChange(value === category.key ? '' : category.key)}>
            <Icon size={14} /> {category.label} <span className="tnum opacity-70">{num(category.count)}</span>
          </Chip>
        )
      })}
    </ChipRow>
  )
}

function StoreChips({
  facets,
  selected,
  onToggle,
  onClear,
  brochuresOnly,
}: {
  facets?: PromoFacets
  selected: string[]
  onToggle: (slug: string) => void
  onClear: () => void
  brochuresOnly: boolean
}) {
  if (!facets) return <Skeleton className="h-8 w-full max-w-xl" />
  const order = facets.segments.map((segment) => segment.key)
  const stores = facets.stores
    .filter((store) => (brochuresOnly ? store.has_brochures : store.has_offers) || selected.includes(store.slug))
    .sort((a, b) => order.indexOf(a.segment) - order.indexOf(b.segment) || b.count - a.count || a.name.localeCompare(b.name))
  if (!stores.length) return null
  const labels = Object.fromEntries(facets.segments.map((segment) => [segment.key, segment.label]))
  let lastSegment = ''
  return (
    <ChipRow label="Stores">
      <Chip className="h-8 shrink-0 px-3 text-[13px]" active={!selected.length} onClick={onClear}>All stores</Chip>
      {stores.map((store) => {
        const divider = store.segment !== lastSegment
        lastSegment = store.segment
        return (
          <span key={store.slug} className="contents">
            {divider && (
              <span className="hidden shrink-0 items-center pl-2 text-[11px] uppercase tracking-wide faint sm:inline-flex">
                {labels[store.segment] ?? store.segment}
              </span>
            )}
            <Chip className="h-8 shrink-0 px-3 text-[13px]"
              active={selected.includes(store.slug)}
              onClick={() => onToggle(store.slug)}
              title={brochuresOnly ? undefined : `${store.count} offers at ${store.name} with the current filters`}
            >
              <StoreDot store={store} />
              {store.name}
              {!brochuresOnly && <span className="tnum opacity-70">{num(store.count)}</span>}
            </Chip>
          </span>
        )
      })}
    </ChipRow>
  )
}

const StoreDot = ({ store, className }: { store?: Pick<PromoStore, 'color'>; className?: string }) => (
  <span
    aria-hidden
    className={cn('inline-block h-2.5 w-2.5 shrink-0 rounded-full ring-1 ring-black/10', className)}
    style={{ background: store?.color ?? 'var(--border-strong)' }}
  />
)

// ---------------------------------------------------------------- cards
const PromoCard = memo(function PromoCard({ item, store }: { item: Promotion; store?: PromoStore }) {
  const [broken, setBroken] = useState(false)
  const Icon = CATEGORY_ICONS[item.category] ?? Package
  const when = validity(item.valid_from, item.valid_to)
  const body = (
    <>
      <div className="relative aspect-square w-full shrink-0 overflow-hidden bg-white">
        {item.image_url && !broken ? (
          <img
            src={item.image_url}
            alt=""
            loading="lazy"
            decoding="async"
            referrerPolicy="no-referrer"
            onError={() => setBroken(true)}
            className="absolute inset-0 h-full w-full object-contain p-3"
          />
        ) : (
          <div className="absolute inset-0 grid place-items-center bg-[var(--bg-subtle)] faint">
            <Icon size={28} />
          </div>
        )}
        {item.discount_pct != null && item.discount_pct >= 1 && (
          <span className="absolute left-2 top-2 rounded-md bg-[var(--color-down)] px-1.5 py-0.5 text-xs font-semibold text-white tnum shadow-sm">
            −{Math.round(item.discount_pct)}%
          </span>
        )}
        {item.loyalty && (
          <span className="absolute bottom-2 left-2 inline-flex items-center gap-1 rounded-md bg-black/70 px-1.5 py-0.5 text-[10px] font-medium text-white">
            <CreditCard size={11} /> {item.loyalty}
          </span>
        )}
      </div>
      <div className="flex flex-1 flex-col p-3">
        <p className="flex items-center gap-1.5 text-xs muted">
          <StoreDot store={store} className="h-2 w-2" />
          {item.chain_name}
        </p>
        <p className="mt-1 line-clamp-2 min-h-[2.5rem] text-sm font-medium leading-snug" title={item.title}>{item.title}</p>
        <div className="mt-auto flex flex-wrap items-baseline gap-x-2 pt-2">
          {item.price_eur != null ? <strong className="text-lg tracking-tight tnum">{money(item.price_eur)}</strong> : <span className="text-xs muted">Price in brochure</span>}
          {item.old_price_eur != null && <s className="text-xs faint tnum">{money(item.old_price_eur)}</s>}
          {item.unit && <span className="text-xs faint">{item.unit}</span>}
        </div>
        {item.insight && <InsightNote insight={item.insight} />}
        {when && (
          <p
            className={cn(
              'mt-1 text-xs',
              when.tone === 'warn' && 'font-medium text-amber-600 dark:text-amber-400',
              when.tone === 'accent' && 'font-medium text-[var(--accent)]',
              when.tone === 'plain' && 'faint',
            )}
          >
            {when.text}
          </p>
        )}
      </div>
    </>
  )
  const className = 'surface group flex flex-1 flex-col overflow-hidden transition-colors hover:border-[var(--border-strong)]'
  return (
    <div className="relative flex">
      {item.url ? (
        <a href={item.url} target="_blank" rel="noreferrer" className={className}>{body}</a>
      ) : (
        <div className={className}>{body}</div>
      )}
      <AddToListButton target={{ kind: 'promotion', ref_id: item.id, title: item.title }} className="absolute right-2 top-2" />
    </div>
  )
})

function GridSkeleton() {
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
      {Array.from({ length: 10 }, (_, i) => <Skeleton key={i} className="aspect-[3/4]" />)}
    </div>
  )
}

function BrochureSection({
  brochures,
  pending,
  error,
  storeMap,
  emptyAction,
}: {
  brochures?: Brochure[]
  pending: boolean
  error: unknown
  storeMap: Record<string, PromoStore>
  emptyAction?: ReactNode
}) {
  const current = brochures?.filter((b) => !b.upcoming) ?? []
  const upcoming = brochures?.filter((b) => b.upcoming) ?? []
  return (
    <section className="mt-5" aria-label="Brochures">
      {!!error && <ErrorNote error={error} />}
      {pending && <GridSkeleton />}
      {!pending && !brochures?.length && (
        <EmptyState icon={<BookOpen size={24} />} title="No brochures yet" description="Weekly leaflets appear here after the stores are checked." action={emptyAction} />
      )}
      {[
        { title: 'Current', list: current },
        { title: 'Coming soon', list: upcoming },
      ]
        .filter((group) => group.list.length)
        .map((group) => (
          <div key={group.title} className="mb-8">
            <h2 className="mb-3 text-sm font-semibold">
              {group.title} <span className="font-normal faint tnum">{group.list.length}</span>
            </h2>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6">
              {group.list.map((brochure) => <BrochureCard key={brochure.id} brochure={brochure} store={storeMap[brochure.chain]} />)}
            </div>
          </div>
        ))}
    </section>
  )
}

function BrochureCard({ brochure, store }: { brochure: Brochure; store?: PromoStore }) {
  const [broken, setBroken] = useState(false)
  return (
    <div className="surface group flex flex-col overflow-hidden transition-colors hover:border-[var(--border-strong)]">
      <a href={brochure.url} target="_blank" rel="noreferrer" className="relative block aspect-[3/4] w-full shrink-0 overflow-hidden bg-[var(--bg-subtle)]" aria-label={`Open ${brochure.chain_name} brochure`}>
        {brochure.cover_url && !broken ? (
          <img src={brochure.cover_url} alt="" loading="lazy" decoding="async" referrerPolicy="no-referrer" onError={() => setBroken(true)} className="absolute inset-0 h-full w-full object-cover object-top" />
        ) : (
          <div className="grid h-full place-items-center p-4 text-center">
            <div>
              <StoreDot store={store} className="mx-auto mb-2 h-6 w-6" />
              <p className="text-sm font-semibold">{brochure.chain_name}</p>
            </div>
          </div>
        )}
      </a>
      <div className="flex flex-1 flex-col p-3">
        <p className="flex items-center gap-1.5 text-xs muted">
          <StoreDot store={store} className="h-2 w-2" /> {brochure.chain_name}
        </p>
        <a href={brochure.url} target="_blank" rel="noreferrer" className="mt-1 line-clamp-2 text-sm font-medium leading-snug hover:underline" title={brochure.title}>
          {brochure.title}
        </a>
        <p className={cn('mt-auto pt-2 text-xs', brochure.upcoming ? 'font-medium text-[var(--accent)]' : 'faint')}>
          {dateRange(brochure.valid_from, brochure.valid_to)}
          {brochure.page_count ? ` · ${brochure.page_count} pages` : ''}
        </p>
        {brochure.pdf_url && brochure.pdf_url !== brochure.url && (
          <a href={brochure.pdf_url} target="_blank" rel="noreferrer" className="mt-1 inline-flex items-center gap-1 text-xs text-[var(--accent)] hover:underline">
            <FileText size={12} /> PDF
          </a>
        )}
      </div>
    </div>
  )
}
