import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BellPlus,
  BrainCircuit,
  Building2,
  ChevronDown,
  ExternalLink,
  MapPin,
  RefreshCw,
  RotateCcw,
  SlidersHorizontal,
} from 'lucide-react'
import { downloadFile } from '@/lib/download'
import { PageHeader } from '@/components/Layout'
import { SimplePriceChart } from '@/components/PriceChart'
import { PropertyLocationFields } from '@/components/PropertyLocationFields'
import { PropertyMap } from '@/components/PropertyMap'
import { WatchModal } from '@/components/WatchModal'
import {
  Badge,
  Button,
  Checkbox,
  EmptyState,
  ErrorNote,
  Input,
  Modal,
  Select,
  Skeleton,
  SourceChip,
  useToast,
} from '@/components/ui'
import { api, streamPropertyCollection } from '@/lib/api'
import type { Listing, ListingMapGroup, Source } from '@/lib/api'
import {
  ago,
  cn,
  currencySymbol,
  dateLabel,
  money,
  num,
  PROPERTY_LABELS,
  publishedLabel,
  typedToBase,
} from '@/lib/format'
import { ChoiceChips, SourcePicker, toggled } from '@/components/SourcePicker'
import type { PickerSource } from '@/components/SourcePicker'
import { useDebounced } from '@/lib/hooks'

type Form = {
  region: string
  city: string
  districts: string[]
  propertyTypes: string[]
  minPrice: string
  maxPrice: string
  minArea: string
  maxArea: string
  minRooms: string
  maxRooms: string
  maxPpm: string
  sourceIds: string[]
  minFloor: string
  maxFloor: string
  notGround: boolean
  notTop: boolean
  minYear: string
  maxYear: string
  postedWithin: string
  reducedWithin: string
  sort: string
  hasWater: boolean
  hasElectricity: boolean
}

const EMPTY: Form = {
  region: '',
  city: '',
  districts: [],
  propertyTypes: [],
  minPrice: '',
  maxPrice: '',
  minArea: '',
  maxArea: '',
  minRooms: '',
  maxRooms: '',
  maxPpm: '',
  sourceIds: [],
  minFloor: '',
  maxFloor: '',
  notGround: false,
  notTop: false,
  minYear: '',
  maxYear: '',
  postedWithin: '',
  reducedWithin: '',
  sort: 'newest',
  hasWater: false,
  hasElectricity: false,
}

// Filters behind the "Building and floor" toggle, counted on its badge.
const MORE_KEYS = ['minFloor', 'maxFloor', 'notGround', 'notTop', 'minYear', 'maxYear'] as const

const optionalNumber = (value: string) => (value ? Number(value) : undefined)
// Water and electricity only mean something for land.
const UTILITY_TYPES = ['plot', 'land']
const utilityFilters = (types: string[]) =>
  types.length > 0 && types.every((type) => UTILITY_TYPES.includes(type))

// Typing "150000" into a price box should be one request, not six.
type CollectionProgress = {
  label: string
  detail: string
  ai?: { available: boolean; provider: string | null }
  sources: Record<
    string,
    {
      name: string
      status: 'searching' | 'done' | 'degraded' | 'error'
      found: number
      new: number
      changed: number
      error?: string
    }
  >
  done: boolean
  totals?: { found: number; new: number; changed: number }
}

export function PropertyPage() {
  const [form, setForm] = useState<Form>(EMPTY)
  const [page, setPage] = useState(0)
  const [refreshing, setRefreshing] = useState(false)
  const [collection, setCollection] = useState<CollectionProgress | null>(null)
  const [selected, setSelected] = useState<number | null>(null)
  const [tracking, setTracking] = useState(false)
  const [showMore, setShowMore] = useState(false)
  const collectionCleanup = useRef<(() => void) | null>(null)
  const client = useQueryClient()
  const toast = useToast()
  const set = (key: keyof Form, value: string) => setForm((current) => ({ ...current, [key]: value }))
  const query = useDebounced(form, 350)

  const params = useMemo(
    () => ({
      kind: 'real_estate',
      region: query.region || undefined,
      city: query.city || undefined,
      districts: query.districts,
      property_types: query.propertyTypes,
      min_price: typedToBase(query.minPrice),
      max_price: typedToBase(query.maxPrice),
      min_area: query.minArea || undefined,
      max_area: query.maxArea || undefined,
      min_rooms: query.minRooms || undefined,
      max_rooms: query.maxRooms || undefined,
      max_price_per_m2: typedToBase(query.maxPpm),
      source_ids: query.sourceIds,
      min_floor: query.minFloor || undefined,
      max_floor: query.maxFloor || undefined,
      not_ground_floor: query.notGround || undefined,
      not_top_floor: query.notTop || undefined,
      min_year: query.minYear || undefined,
      max_year: query.maxYear || undefined,
      posted_within_days: query.postedWithin || undefined,
      reduced_within_days: query.reducedWithin || undefined,
      has_water: query.hasWater || undefined,
      has_electricity: query.hasElectricity || undefined,
      sort: query.sort,
      limit: 100,
      offset: page * 100,
    }),
    [query, page],
  )
  const criteria = useMemo(
    () => ({
      kind: 'real_estate',
      region: form.region || undefined,
      city: form.city || undefined,
      districts: form.districts,
      property_types: form.propertyTypes,
      min_price_eur: typedToBase(form.minPrice),
      max_price_eur: typedToBase(form.maxPrice),
      min_area_m2: optionalNumber(form.minArea),
      max_area_m2: optionalNumber(form.maxArea),
      min_rooms: optionalNumber(form.minRooms),
      max_rooms: optionalNumber(form.maxRooms),
      max_price_per_m2_eur: typedToBase(form.maxPpm),
      has_water: form.hasWater,
      has_electricity: form.hasElectricity,
      max_pages: 3,
      limit: 100,
    }),
    [form],
  )

  // The map shows every match, not just this page, grouped by area.
  const mapParams = useMemo(
    () => ({ ...params, sort: undefined, limit: undefined, offset: undefined }),
    [params],
  )
  const map = useQuery({
    queryKey: ['property-map', mapParams],
    queryFn: () => api.listingMap(mapParams),
    placeholderData: keepPreviousData,
  })
  const showArea = useCallback((group: ListingMapGroup) => {
    setForm((current) => ({ ...current, region: '', city: group.city, districts: group.districts }))
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }, [])
  const listings = useQuery({
    queryKey: ['property', params],
    queryFn: () => api.listings(params),
    // Keep the current list on screen while the next filter result loads,
    // instead of flashing a skeleton on every change.
    placeholderData: keepPreviousData,
  })
  // Re-fit the map when the filters change, not on every refetch while a
  // refresh streams in (that snapped the map back under the user's cursor).
  const mapFitKey = JSON.stringify(mapParams)
  const facets = useQuery({
    queryKey: ['property-facets', form.city, form.region],
    queryFn: () => api.propertyFacets(form.city || undefined, form.region || undefined),
  })
  const sources = useQuery({
    queryKey: ['property-sources'],
    queryFn: () => api.sources({ kind: 'real_estate' }),
  })

  useEffect(() => () => collectionCleanup.current?.(), [])

  useEffect(() => setPage(0), [query])

  const startRefresh = () => {
    collectionCleanup.current?.()
    setRefreshing(true)
    setCollection({
      label: `Preparing property search in ${form.city || form.region}`,
      detail: 'Connecting to the collection stream',
      sources: {},
      done: false,
    })
    collectionCleanup.current = streamPropertyCollection(criteria, form.sourceIds.map(Number), (event) => {
      if (event.type === 'progress') {
        setCollection((current) => current && { ...current, label: event.label, detail: event.detail })
      } else if (event.type === 'ai') {
        setCollection(
          (current) =>
            current && {
              ...current,
              label: event.label,
              detail: event.detail,
              ai: { available: event.available, provider: event.provider },
            },
        )
      } else if (event.type === 'start') {
        setCollection(
          (current) =>
            current && {
              ...current,
              label: 'Collecting properties from portals',
              sources: Object.fromEntries(
                event.sources.map((source) => [
                  source.slug,
                  { name: source.name, status: 'searching', found: 0, new: 0, changed: 0 },
                ]),
              ),
            },
        )
      } else if (event.type === 'source') {
        setCollection(
          (current) =>
            current && {
              ...current,
              sources: {
                ...current.sources,
                [event.source]: {
                  name: current.sources[event.source]?.name ?? event.source,
                  status:
                    event.status === 'error' || event.status === 'blocked' || event.error
                      ? 'error'
                      : event.status === 'degraded'
                        ? 'degraded'
                        : 'done',
                  found: event.found,
                  new: event.new,
                  changed: event.changed,
                  ...(event.error ? { error: event.error } : {}),
                },
              },
            },
        )
        client.invalidateQueries({ queryKey: ['property'] })
        client.invalidateQueries({ queryKey: ['property-map'] })
        client.invalidateQueries({ queryKey: ['property-facets'] })
      } else if (event.type === 'done') {
        setRefreshing(false)
        setCollection(
          (current) =>
            current && {
              ...current,
              label: 'Property refresh complete',
              detail: `${event.found} listings checked · ${event.new} new · ${event.changed} changed`,
              done: true,
              totals: event,
            },
        )
        client.invalidateQueries({ queryKey: ['property'] })
        client.invalidateQueries({ queryKey: ['property-map'] })
        client.invalidateQueries({ queryKey: ['property-facets'] })
        toast(`Property refresh complete: ${event.new} new listings`)
      } else if (event.type === 'error') {
        setRefreshing(false)
        setCollection(
          (current) =>
            current && { ...current, label: 'Property refresh stopped', detail: event.error, done: true },
        )
        toast(event.error, 'error')
      }
    })
  }
  const sourceMap = useMemo(
    () => new Map((sources.data ?? []).map((source) => [source.id, source])),
    [sources.data],
  )
  const activeFilters = Object.entries(form).filter(
    ([key, value]) => (Array.isArray(value) ? value.length > 0 : Boolean(value)) && key !== 'sort',
  ).length
  const moreActive = MORE_KEYS.filter((key) => Boolean(form[key])).length
  const pickerSources: PickerSource[] = (sources.data ?? [])
    .filter((source) => source.enabled || form.sourceIds.includes(String(source.id)))
    .map((source) => {
      const run = collection?.sources[source.slug]
      return {
        key: String(source.id),
        name: source.name,
        count: run && run.status !== 'searching' ? run.found : null,
        warn:
          run?.status === 'error'
            ? `Last refresh failed: ${run.error ?? 'unknown error'}`
            : source.needs_attention
              ? 'This portal needs attention on the Sources page'
              : !source.enabled
                ? 'Switched off on the Sources page'
                : undefined,
        title: run ? `${run.found} found, ${run.new} new in the last refresh` : undefined,
      }
    })

  return (
    <>
      <PageHeader
        title="Property"
        description="Browse collected listings or choose a region or settlement and fetch fresh results from every enabled property portal."
        actions={
          <div className="flex flex-wrap gap-2">
            <Button
              loading={refreshing}
              disabled={(!form.city && !form.region) || refreshing}
              onClick={startRefresh}
              title={!form.city && !form.region ? 'Choose a region or settlement first' : undefined}
            >
              <RefreshCw size={15} /> Refresh sources
            </Button>
            <Button variant="primary" onClick={() => setTracking(true)}>
              <BellPlus size={15} /> Track criteria
            </Button>
          </div>
        }
      />

      <section className="surface mb-4 p-3 sm:p-4">
        <div className="mb-3 flex items-center justify-between">
          <div className="flex items-center gap-2 text-sm font-medium">
            <SlidersHorizontal size={15} /> Filters{' '}
            {activeFilters > 0 && <Badge tone="accent">{activeFilters}</Badge>}
          </div>
          <Button variant="ghost" size="sm" disabled={!activeFilters} onClick={() => setForm(EMPTY)}>
            <RotateCcw size={14} /> Reset
          </Button>
        </div>
        <div className="grid grid-cols-2 gap-3 [&>*:nth-child(-n+4)]:col-span-2 sm:[&>*:nth-child(-n+4)]:col-span-1 lg:grid-cols-4 xl:grid-cols-6">
          <PropertyLocationFields
            region={form.region}
            city={form.city}
            cities={facets.data?.cities ?? []}
            onChange={(region, city) => setForm((current) => ({ ...current, region, city, districts: [] }))}
          />
          <MultiSelect
            label="Neighbourhoods"
            emptyLabel="All neighbourhoods"
            noun={['neighbourhood', 'neighbourhoods']}
            disabled={!form.city || !facets.data?.districts.length}
            options={(facets.data?.districts ?? []).map((item) => ({
              value: item.value,
              label: `${item.value} (${item.count})`,
            }))}
            selected={form.districts}
            onChange={(districts) => setForm((current) => ({ ...current, districts }))}
          />
          <MultiSelect
            label="Property types"
            emptyLabel="Any property type"
            noun={['type', 'types']}
            options={(facets.data?.property_types ?? []).map((item) => ({
              value: item.value,
              label: item.label ?? PROPERTY_LABELS[item.value] ?? item.value,
            }))}
            selected={form.propertyTypes}
            onChange={(propertyTypes) =>
              setForm((current) => ({
                ...current,
                propertyTypes,
                hasWater: utilityFilters(propertyTypes) && current.hasWater,
                hasElectricity: utilityFilters(propertyTypes) && current.hasElectricity,
              }))
            }
          />
          <Input
            type="number"
            min="0"
            value={form.minPrice}
            onChange={(event) => set('minPrice', event.target.value)}
            placeholder={`Min price ${currencySymbol()}`}
            aria-label="Minimum price"
          />
          <Input
            type="number"
            min="0"
            value={form.maxPrice}
            onChange={(event) => set('maxPrice', event.target.value)}
            placeholder={`Max price ${currencySymbol()}`}
            aria-label="Maximum price"
          />
          <Input
            type="number"
            min="0"
            value={form.minArea}
            onChange={(event) => set('minArea', event.target.value)}
            placeholder="Min area m²"
            aria-label="Minimum area"
          />
          <Input
            type="number"
            min="0"
            value={form.maxArea}
            onChange={(event) => set('maxArea', event.target.value)}
            placeholder="Max area m²"
            aria-label="Maximum area"
          />
          <Select
            value={form.minRooms}
            onChange={(event) => set('minRooms', event.target.value)}
            aria-label="Minimum rooms"
          >
            <option value="">Min rooms</option>
            {[1, 2, 3, 4, 5].map((n) => (
              <option key={n} value={n}>
                {n}
                {n === 5 ? '+' : ''}
              </option>
            ))}
          </Select>
          <Select
            value={form.maxRooms}
            onChange={(event) => set('maxRooms', event.target.value)}
            aria-label="Maximum rooms"
          >
            <option value="">Max rooms</option>
            {[1, 2, 3, 4, 5].map((n) => (
              <option key={n} value={n}>
                {n}
                {n === 5 ? '+' : ''}
              </option>
            ))}
          </Select>
          <Input
            type="number"
            min="0"
            value={form.maxPpm}
            onChange={(event) => set('maxPpm', event.target.value)}
            placeholder={`Max ${currencySymbol()}/m²`}
            aria-label="Maximum price per square metre"
          />
          <Select value={form.sort} onChange={(event) => set('sort', event.target.value)} aria-label="Sort">
            <option value="newest">Recently added</option>
            <option value="posted">Newest published</option>
            <option value="price_asc">Lowest price</option>
            <option value="price_desc">Highest price</option>
            <option value="ppm_asc">Lowest {currencySymbol()}/m²</option>
          </Select>
          {utilityFilters(form.propertyTypes) && (
            <div className="col-span-2 flex min-h-9.5 items-center gap-4 rounded-[var(--radius-control)] border border-[var(--border)] px-3">
              <Checkbox
                checked={form.hasWater}
                onChange={(hasWater) => setForm((current) => ({ ...current, hasWater }))}
                label="Water available"
              />
              <Checkbox
                checked={form.hasElectricity}
                onChange={(hasElectricity) => setForm((current) => ({ ...current, hasElectricity }))}
                label="Electricity available"
              />
            </div>
          )}
        </div>
        <div className="mt-3 space-y-3 border-t border-[var(--border)] pt-3">
          <SourcePicker
            label="Property portals"
            allLabel="All portals"
            loading={sources.isPending}
            sources={pickerSources}
            selected={form.sourceIds}
            onToggle={(id) =>
              setForm((current) => ({ ...current, sourceIds: toggled(current.sourceIds, id) }))
            }
            onClear={() => setForm((current) => ({ ...current, sourceIds: [] }))}
          />
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
            <ChoiceChips
              label="Published"
              value={form.postedWithin}
              onChange={(postedWithin) => set('postedWithin', postedWithin)}
              options={[
                { value: '', label: 'Any time' },
                { value: '1', label: 'Today' },
                { value: '7', label: '7 days' },
                { value: '30', label: '30 days' },
              ]}
            />
            <Checkbox
              checked={form.reducedWithin === '30'}
              onChange={(on) => set('reducedWithin', on ? '30' : '')}
              label="Price cut in the last 30 days"
            />
            <Button
              variant="ghost"
              size="sm"
              aria-expanded={showMore}
              aria-controls="property-more-filters"
              onClick={() => setShowMore((open) => !open)}
            >
              <ChevronDown
                size={14}
                className={cn('transition-transform motion-reduce:transition-none', showMore && 'rotate-180')}
              />
              Building and floor
              {moreActive > 0 && <Badge tone="accent">{moreActive}</Badge>}
            </Button>
          </div>
          {showMore && (
            <div
              id="property-more-filters"
              className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-6"
            >
              <Input
                type="number"
                min="0"
                value={form.minFloor}
                onChange={(event) => set('minFloor', event.target.value)}
                placeholder="Min floor"
                aria-label="Minimum floor"
              />
              <Input
                type="number"
                min="0"
                value={form.maxFloor}
                onChange={(event) => set('maxFloor', event.target.value)}
                placeholder="Max floor"
                aria-label="Maximum floor"
              />
              <Input
                type="number"
                min="1800"
                max="2100"
                value={form.minYear}
                onChange={(event) => set('minYear', event.target.value)}
                placeholder="Built from (year)"
                aria-label="Built from year"
              />
              <Input
                type="number"
                min="1800"
                max="2100"
                value={form.maxYear}
                onChange={(event) => set('maxYear', event.target.value)}
                placeholder="Built until (year)"
                aria-label="Built until year"
              />
              <div className="flex min-h-9.5 items-center gap-4 rounded-[var(--radius-control)] border border-[var(--border)] px-3 sm:col-span-2">
                <Checkbox
                  checked={form.notGround}
                  onChange={(notGround) => setForm((current) => ({ ...current, notGround }))}
                  label="Not ground floor"
                />
                <Checkbox
                  checked={form.notTop}
                  onChange={(notTop) => setForm((current) => ({ ...current, notTop }))}
                  label="Not top floor"
                />
              </div>
              <p className="text-xs faint sm:col-span-2 lg:col-span-4 xl:col-span-6">
                Floor and year filters hide listings whose portal does not give them.
              </p>
            </div>
          )}
        </div>
        {!form.city && (
          <p className="mt-3 text-xs faint">
            Choose a region to search all its towns and villages, or enter a settlement to narrow the search.
            With no location selected, results show all collected properties.
          </p>
        )}
      </section>

      {collection && <PropertyCollectionProgress progress={collection} />}

      {listings.isPending && <Skeleton className="h-96" />}
      {listings.error && <ErrorNote error={listings.error} />}
      {listings.data && (
        <div className="mb-3 flex items-center justify-between text-xs muted">
          <span>
            {listings.data.length
              ? `Showing ${page * 100 + 1}-${page * 100 + listings.data.length}`
              : 'No listings on this page'}
          </span>
          {refreshing ? (
            <span className="flex items-center gap-1.5">
              <RefreshCw size={12} className="animate-spin" /> Collecting fresh results…
            </span>
          ) : (
            listings.isPlaceholderData && (
              <span className="flex items-center gap-1.5">
                <RefreshCw size={12} className="animate-spin" /> Updating…
              </span>
            )
          )}
        </div>
      )}
      {listings.data && !listings.data.length && (
        <EmptyState
          icon={<Building2 size={24} />}
          title="No matching property listings"
          description={
            form.city
              ? 'Use Refresh sources to collect this settlement now, or loosen the filters.'
              : 'Choose a region or settlement and refresh the enabled property sources.'
          }
        />
      )}
      {!!listings.data?.length && (
        <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(380px,0.85fr)]">
          <div
            className={cn(
              'surface divide-y divide-[var(--border)] overflow-hidden transition-opacity',
              listings.isPlaceholderData && 'opacity-60',
            )}
          >
            {listings.data.map((listing) => (
              <PropertyCard
                key={listing.id}
                listing={listing}
                source={sourceMap.get(listing.source_id)}
                onOpen={setSelected}
              />
            ))}
          </div>
          <PropertyMap
            data={map.data}
            loading={map.isPending}
            fitKey={mapFitKey}
            onSelect={setSelected}
            onShowArea={showArea}
          />
        </div>
      )}
      {!!listings.data?.length && (page > 0 || listings.data.length === 100) && (
        <div className="mt-5 flex justify-center gap-2">
          <Button disabled={page === 0} onClick={() => setPage((current) => Math.max(0, current - 1))}>
            Previous
          </Button>
          <Badge className="self-center">Page {page + 1}</Badge>
          <Button disabled={listings.data.length < 100} onClick={() => setPage((current) => current + 1)}>
            Next
          </Button>
        </div>
      )}
      <ListingDetails listingId={selected} onClose={() => setSelected(null)} />
      <WatchModal
        open={tracking}
        onClose={() => setTracking(false)}
        initial={{ type: 'real_estate', criteria, source_ids: form.sourceIds.map(Number) }}
      />
    </>
  )
}

function PropertyCollectionProgress({ progress }: { progress: CollectionProgress }) {
  const sources = Object.entries(progress.sources)
  const finished = sources.filter(([, source]) => source.status !== 'searching').length
  const percent = sources.length ? Math.round((finished / sources.length) * 100) : progress.done ? 100 : 5
  return (
    <section
      className="surface mb-5 overflow-hidden"
      aria-live="polite"
      aria-label="Property collection progress"
    >
      <div className="h-1 bg-[var(--bg-subtle)]">
        <div
          className="h-full bg-[var(--cool)] w-full origin-left transition-transform duration-500"
          style={{ transform: `scaleX(${percent / 100})` }}
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
        />
      </div>
      <div className="p-4">
        <div className="flex items-start gap-3">
          <span className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-full bg-[var(--accent-soft)] text-[var(--accent)]">
            <BrainCircuit size={17} />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-medium">{progress.label}</p>
              {progress.ai && (
                <Badge tone={progress.ai.available ? 'accent' : 'neutral'}>
                  {progress.ai.available
                    ? `${progress.ai.provider?.replace('_', ' ')} AI`
                    : 'Rule-based fallback'}
                </Badge>
              )}
            </div>
            <p className="mt-0.5 text-xs muted">{progress.detail}</p>
          </div>
          <span className="shrink-0 text-xs tnum muted">
            {sources.length ? `${finished}/${sources.length} portals` : 'Preparing'}
          </span>
        </div>
        {!!sources.length && (
          <div className="mt-4 flex flex-wrap gap-2 border-t border-[var(--border)] pt-3">
            {sources.map(([slug, source]) => (
              <SourceChip
                key={slug}
                label={source.name}
                status={source.status}
                error={source.error}
                detail={
                  source.status === 'searching'
                    ? null
                    : source.status === 'error'
                      ? 'failed'
                      : source.status === 'degraded'
                        ? 'needs attention'
                        : `${source.found} found · ${source.new} new`
                }
              />
            ))}
          </div>
        )}
      </div>
    </section>
  )
}

function MultiSelect({
  label,
  emptyLabel,
  noun,
  disabled = false,
  options,
  selected,
  onChange,
}: {
  label: string
  emptyLabel: string
  noun: [string, string]
  disabled?: boolean
  options: { value: string; label: string }[]
  selected: string[]
  onChange: (value: string[]) => void
}) {
  const toggle = (value: string) =>
    onChange(selected.includes(value) ? selected.filter((item) => item !== value) : [...selected, value])
  const labelOf = (value: string) =>
    options.find((option) => option.value === value)?.label.replace(/ \(\d+\)$/, '') ?? value
  const summary = !selected.length
    ? emptyLabel
    : selected.length <= 2
      ? selected.map(labelOf).join(', ')
      : `${selected.length} ${noun[1]} selected`
  return (
    <details
      className="relative"
      onToggle={(event) => {
        if (disabled) event.currentTarget.removeAttribute('open')
      }}
    >
      <summary
        aria-label={label}
        className={`flex h-9.5 cursor-pointer list-none items-center rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface)] px-3 text-sm ${disabled ? 'pointer-events-none opacity-45' : ''}`}
      >
        <span className="truncate">{summary}</span>
      </summary>
      <div
        role="group"
        aria-label={label}
        className="absolute z-[1100] mt-1 max-h-72 w-full min-w-64 overflow-y-auto rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface)] p-2 shadow-lg"
      >
        {selected.length > 0 && (
          <button
            type="button"
            className="mb-2 w-full px-1 text-left text-xs text-[var(--accent)]"
            onClick={() => onChange([])}
          >
            Clear selection
          </button>
        )}
        <div className="space-y-2">
          {options.map((item) => (
            <Checkbox
              key={item.value}
              checked={selected.includes(item.value)}
              onChange={() => toggle(item.value)}
              label={item.label}
            />
          ))}
        </div>
      </div>
    </details>
  )
}

const PropertyCard = memo(function PropertyCard({
  listing,
  source,
  onOpen,
}: {
  listing: Listing
  source?: Source
  onOpen: (id: number) => void
}) {
  const image = listing.images[0]
  return (
    <article
      className="flex cursor-pointer gap-3 px-4 py-3 transition-colors hover:bg-[var(--surface-hover)]"
      onClick={() => onOpen(listing.id)}
    >
      <div className="h-20 w-24 shrink-0 overflow-hidden rounded-[var(--radius-control)] bg-[var(--bg-subtle)] sm:h-24 sm:w-32">
        {image ? (
          <img src={image} alt="" className="h-full w-full object-cover" loading="lazy" />
        ) : (
          <div className="grid h-full place-items-center faint">
            <Building2 size={22} />
          </div>
        )}
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex items-start justify-between gap-3">
          <div>
            <div className="mb-1 flex flex-wrap gap-1.5">
              {source && <Badge>{source.name}</Badge>}
              {listing.property_type && (
                <Badge>{PROPERTY_LABELS[listing.property_type] ?? listing.property_type}</Badge>
              )}
              {auctionOf(listing) && <Badge tone="warn">Auction</Badge>}
            </div>
            <h2 className="line-clamp-2 text-sm font-medium">{listing.title}</h2>
            <p className="mt-1 flex items-center gap-1 text-xs faint">
              <MapPin size={11} />
              {[listing.city, listing.district].filter(Boolean).join(', ') ||
                listing.location ||
                'Location unavailable'}
            </p>
          </div>
          <a
            href={listing.url}
            target="_blank"
            rel="noreferrer"
            aria-label="Open listing"
            onClick={(event) => event.stopPropagation()}
          >
            <ExternalLink size={15} className="faint" />
          </a>
        </div>
        <div className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <strong className="tnum text-base font-medium">
            {money(listing.price_eur)}
            {auctionOf(listing) && <span className="ml-1.5 text-xs font-normal faint">starting bid</span>}
          </strong>
          {listing.price_per_m2_eur && (
            <span className="tnum text-xs muted">{money(listing.price_per_m2_eur)}/m²</span>
          )}
          <span className="text-xs muted">
            {[
              listing.area_m2 && `${num(listing.area_m2)} m²`,
              listing.rooms && `${listing.rooms} rooms`,
              listing.floor != null &&
                `floor ${listing.floor}${listing.total_floors ? `/${listing.total_floors}` : ''}`,
              listing.attrs.has_water === true && 'water',
              listing.attrs.has_electricity === true && 'electricity',
              listing.year_built && `built ${listing.year_built}`,
            ]
              .filter(Boolean)
              .join(', ')}
          </span>
          {publishedLabel(listing.posted_at) && (
            <time dateTime={listing.posted_at!} className="text-xs faint">
              {publishedLabel(listing.posted_at)}
            </time>
          )}
        </div>
      </div>
    </article>
  )
})

type Auction = {
  bidding_from?: string
  bidding_to?: string
  announcement_at?: string
  enforcement_agent?: string
  partial_share?: string
}
const auctionOf = (listing: Listing): Auction | null =>
  listing.attrs.auction ? (listing.attrs as Auction) : null
function AuctionNote({ listing }: { listing: Listing }) {
  const auction = auctionOf(listing)
  if (!auction) return null
  return (
    <div className="mt-3 rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--bg-subtle)] p-3 text-sm">
      <p className="font-medium">Court auction · the price is the starting bid</p>
      <p className="mt-1 muted">
        {auction.bidding_from && auction.bidding_to
          ? `Bids accepted ${dateLabel(auction.bidding_from)} - ${dateLabel(auction.bidding_to)}`
          : 'Bidding period on the original listing'}
        {auction.announcement_at ? ` · result announced ${auction.announcement_at}` : ''}
        {auction.enforcement_agent ? ` · ЧСИ ${auction.enforcement_agent}` : ''}
      </p>
      {auction.partial_share && (
        <p className="mt-1 text-[var(--color-up)]">
          Only a {auction.partial_share} share of the property is for sale.
        </p>
      )}
    </div>
  )
}

function ListingDetails({ listingId, onClose }: { listingId: number | null; onClose: () => void }) {
  const detail = useQuery({
    queryKey: ['listing', listingId],
    queryFn: () => api.listing(listingId!),
    enabled: listingId != null,
  })
  const listing = detail.data?.listing
  const toast = useToast()
  const exportCsv = useMutation({
    mutationFn: () => api.listingHistoryCsv(listingId!),
    onSuccess: (csv) => downloadFile(csv, `listing-${listingId}-history.csv`, 'text/csv'),
    onError: (error) => toast(error.message, 'error'),
  })
  return (
    <Modal open={listingId != null} onClose={onClose} title="Property details" wide>
      {detail.isPending && <Skeleton className="h-80" />}
      {detail.error && <ErrorNote error={detail.error} />}
      {listing && (
        <div className="space-y-5">
          {listing.images[0] && (
            <img src={listing.images[0]} alt="" className="h-64 w-full rounded-lg object-cover" />
          )}
          <div>
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3 className="text-lg font-semibold">{listing.title}</h3>
                <p className="mt-1 text-sm muted">
                  {listing.location || [listing.city, listing.district].filter(Boolean).join(', ')}
                </p>
              </div>
              <strong className="text-xl tnum">{money(listing.price_eur)}</strong>
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              {detail.data?.source && <Badge>{detail.data.source.name}</Badge>}
              {listing.area_m2 && <Badge>{num(listing.area_m2)} m²</Badge>}
              {listing.rooms && <Badge>{listing.rooms} rooms</Badge>}
              {listing.year_built && <Badge>built {listing.year_built}</Badge>}
              {listing.attrs.has_water === true && <Badge tone="down">Water available</Badge>}
              {listing.attrs.has_electricity === true && <Badge tone="down">Electricity available</Badge>}
              {listing.price_per_m2_eur && <Badge tone="accent">{money(listing.price_per_m2_eur)}/m²</Badge>}
              {detail.data?.deal?.is_deal && (
                <Badge tone="down">{num(detail.data.deal.discount_pct)}% below comparable</Badge>
              )}
            </div>
            <AuctionNote listing={listing} />
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3 text-sm muted">
            <p>
              {publishedLabel(listing.posted_at) ? `${publishedLabel(listing.posted_at)} · ` : ''}
              Checked {ago(listing.last_seen_at)} ·{' '}
              {detail.data?.area
                ? detail.data.area.area
                  ? `On the map in ${detail.data.area.area}, ${detail.data.area.city}`
                  : `On the map at the centre of ${detail.data.area.city} (no neighbourhood given)`
                : 'Not on the map'}
            </p>
          </div>
          {listing.description && (
            <p className="max-h-40 overflow-y-auto whitespace-pre-line text-sm muted">
              {listing.description}
            </p>
          )}
          <div>
            <div className="mb-2 flex items-center justify-between gap-3">
              <h4 className="text-sm font-medium">Price history</h4>
              <Button size="sm" loading={exportCsv.isPending} onClick={() => exportCsv.mutate()}>
                Export CSV
              </Button>
            </div>
            <SimplePriceChart points={detail.data?.history ?? []} />
          </div>
          <a href={listing.url} target="_blank" rel="noreferrer">
            <Button variant="primary">
              <ExternalLink size={15} /> Open original listing
            </Button>
          </a>
        </div>
      )}
    </Modal>
  )
}
