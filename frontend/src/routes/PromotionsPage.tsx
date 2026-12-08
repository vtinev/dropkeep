import { useEffect, useMemo, useRef, useState } from 'react'
import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { BellPlus, RefreshCw, Search, Tag, X } from 'lucide-react'
import { AddToListButton } from '@/components/AddToList'
import { PageHeader } from '@/components/Layout'
import { PromoWatchModal } from '@/components/PromoWatchModal'
import {
  Button,
  EmptyState,
  ErrorNote,
  Input,
  SegmentedControl,
  Select,
  Toggle,
  useToast,
} from '@/components/ui'
import { api } from '@/lib/api'
import { PromoActivityPanel } from '@/components/PromoActivity'
import { ago, cn, num, parseApiDate } from '@/lib/format'
import { useDebounced } from '@/lib/hooks'
import { PromoCard, GridSkeleton } from '@/components/promotions/PromoCard'
import { CategoryChips, StoreChips } from '@/components/promotions/PromotionFilters'
import { BrochureSection } from '@/components/promotions/Brochures'

const PAGE = 48

type Tab = 'offers' | 'brochures'
type When = 'now' | 'upcoming'
type Sort = 'discount' | 'price' | 'ending' | 'newest'

// Per-viewer conveniences only; the page works the same without storage.
function usePersisted<T>(key: string, initial: T) {
  const [value, setValue] = useState<T>(() => {
    try {
      const raw = localStorage.getItem(`dropkeep.promos.${key}`)
      return raw ? (JSON.parse(raw) as T) : initial
    } catch {
      return initial
    }
  })
  useEffect(() => {
    try {
      localStorage.setItem(`dropkeep.promos.${key}`, JSON.stringify(value))
    } catch {
      /* storage unavailable */
    }
  }, [key, value])
  return [value, setValue] as const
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
  // The search words without "-word" exclusions: what to write on a list when nothing matches.
  const plainQuery = q
    .split(/\s+/)
    .filter((word) => word && !word.startsWith('-'))
    .join(' ')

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
            <Search
              size={15}
              className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 faint"
            />
            <Input
              ref={searchRef}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder={
                tab === 'offers'
                  ? 'Search offers - coffee, drill…  (-word leaves it out)'
                  : 'Search is for offers; brochures are listed by store'
              }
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

        {tab === 'offers' && <CategoryChips facets={facets.data} value={category} onChange={setCategory} />}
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
              <button
                type="button"
                onClick={clearFilters}
                className="text-xs font-medium text-[var(--accent)] hover:underline"
              >
                Clear filters
              </button>
            )}
            <Button
              size="sm"
              onClick={() => setAlertOpen(true)}
              title="Get these offers in Telegram on a schedule"
            >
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
              <Select
                value={minDiscount}
                onChange={(event) => setMinDiscount(event.target.value)}
                aria-label="Minimum discount"
                className="h-8 text-[13px]"
              >
                <option value="">Any discount</option>
                <option value="20">20% off or more</option>
                <option value="30">30% off or more</option>
                <option value="50">50% off or more</option>
              </Select>
              <Select
                value={sort}
                onChange={(event) => setSort(event.target.value as Sort)}
                aria-label="Sort offers"
                className="h-8 text-[13px]"
              >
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
          {!offers.isPending &&
            !items.length &&
            (neverCollected ? (
              <EmptyState
                icon={<Tag size={24} />}
                title="No promotions collected yet"
                description="Collect this week's offers and brochures from the stores Dropkeep knows about. It takes a minute or two."
                action={
                  <Button variant="primary" onClick={() => refresh.mutate()} loading={refresh.isPending}>
                    Collect offers
                  </Button>
                }
              />
            ) : refreshing ? (
              <EmptyState
                icon={<RefreshCw size={24} className="animate-spin" />}
                title="Checking stores…"
                description="Offers appear here as each store finishes."
              />
            ) : (
              <EmptyState
                icon={<Search size={24} />}
                title="No offers match"
                description={
                  plainQuery
                    ? `No ${when === 'upcoming' ? 'upcoming ' : ''}offer matches “${plainQuery}”${hasFilters ? ' with these filters' : ''}. You can still put it on a shopping list as a plain line.`
                    : when === 'upcoming'
                      ? 'No upcoming offers have been announced for this selection yet.'
                      : 'Try another category or store, or clear the filters.'
                }
                action={
                  plainQuery || hasFilters ? (
                    <div className="flex flex-wrap justify-center gap-2">
                      {plainQuery && (
                        <AddToListButton
                          variant="button"
                          target={{ kind: 'custom', title: plainQuery }}
                          label={`Add “${plainQuery}” to a list`}
                        />
                      )}
                      {hasFilters && <Button onClick={clearFilters}>Clear filters</Button>}
                    </div>
                  ) : undefined
                }
              />
            ))}
          {!!items.length && (
            <div
              className={cn(
                'grid grid-cols-1 gap-2 min-[360px]:grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 transition-opacity',
                offers.isPlaceholderData && 'opacity-60',
              )}
            >
              {items.map((item) => (
                <PromoCard key={item.id} item={item} store={storeMap[item.chain]} />
              ))}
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
              <Button variant="primary" onClick={() => refresh.mutate()} loading={refresh.isPending}>
                Collect brochures
              </Button>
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
  const exclude = terms
    .filter((t) => t.startsWith('-'))
    .map((t) => t.slice(1))
    .filter(Boolean)
  return { keywords: include.length ? [include.join(' ')] : [], exclude }
}
