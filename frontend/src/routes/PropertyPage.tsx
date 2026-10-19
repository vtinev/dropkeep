import { memo, useEffect, useMemo, useRef, useState } from 'react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, BellPlus, BrainCircuit, Building2, Check, Circle, ExternalLink, MapPin, RefreshCw, RotateCcw, SlidersHorizontal } from 'lucide-react'
import { CircleMarker, MapContainer, Popup, TileLayer, useMap } from 'react-leaflet'
import { latLngBounds } from 'leaflet'
import { PageHeader } from '@/components/Layout'
import { SimplePriceChart } from '@/components/PriceChart'
import { Badge, Button, Checkbox, EmptyState, ErrorNote, Input, Modal, Select, Skeleton, useToast } from '@/components/ui'
import { api, streamPropertyCollection } from '@/lib/api'
import type { Listing, Source } from '@/lib/api'
import { money, num, PROPERTY_LABELS } from '@/lib/format'

type Form = {
  city: string
  districts: string[]
  propertyType: string
  minPrice: string
  maxPrice: string
  minArea: string
  maxArea: string
  minRooms: string
  maxRooms: string
  maxPpm: string
  sourceId: string
  sort: string
  hasWater: boolean
  hasElectricity: boolean
}

const EMPTY: Form = {
  city: '', districts: [], propertyType: '', minPrice: '', maxPrice: '', minArea: '',
  maxArea: '', minRooms: '', maxRooms: '', maxPpm: '', sourceId: '', sort: 'newest',
  hasWater: false, hasElectricity: false,
}

const optionalNumber = (value: string) => value ? Number(value) : undefined

// Typing "150000" into a price box should be one request, not six.
function useDebounced<T>(value: T, delay = 350): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return debounced
}

type CollectionProgress = {
  label: string
  detail: string
  ai?: { available: boolean; provider: string | null }
  sources: Record<string, { name: string; status: 'searching' | 'done' | 'degraded' | 'error'; found: number; new: number; changed: number; error?: string }>
  done: boolean
  totals?: { found: number; new: number; changed: number }
}

export function PropertyPage() {
  const [form, setForm] = useState<Form>(EMPTY)
  const [page, setPage] = useState(0)
  const [refreshing, setRefreshing] = useState(false)
  const [collection, setCollection] = useState<CollectionProgress | null>(null)
  const [selected, setSelected] = useState<number | null>(null)
  const collectionCleanup = useRef<(() => void) | null>(null)
  const client = useQueryClient()
  const toast = useToast()
  const set = (key: keyof Form, value: string) => setForm((current) => ({ ...current, [key]: value }))
  const query = useDebounced(form)

  const params = useMemo(() => ({
    kind: 'real_estate', city: query.city || undefined, districts: query.districts,
    property_type: query.propertyType || undefined,
    min_price: query.minPrice || undefined, max_price: query.maxPrice || undefined,
    min_area: query.minArea || undefined, max_area: query.maxArea || undefined,
    min_rooms: query.minRooms || undefined, max_rooms: query.maxRooms || undefined,
    max_price_per_m2: query.maxPpm || undefined, source_id: query.sourceId || undefined,
    has_water: query.hasWater || undefined, has_electricity: query.hasElectricity || undefined,
    sort: query.sort, limit: 100, offset: page * 100,
  }), [query, page])
  const criteria = useMemo(() => ({
    kind: 'real_estate', city: form.city || undefined,
    districts: form.districts, property_type: form.propertyType || undefined,
    min_price_eur: optionalNumber(form.minPrice), max_price_eur: optionalNumber(form.maxPrice),
    min_area_m2: optionalNumber(form.minArea), max_area_m2: optionalNumber(form.maxArea),
    min_rooms: optionalNumber(form.minRooms), max_rooms: optionalNumber(form.maxRooms),
    max_price_per_m2_eur: optionalNumber(form.maxPpm),
    has_water: form.hasWater, has_electricity: form.hasElectricity, max_pages: 3, limit: 100,
  }), [form])

  const listings = useQuery({
    queryKey: ['property', params], queryFn: () => api.listings(params),
    // Keep the current list on screen while the next filter result loads,
    // instead of flashing a skeleton on every change.
    placeholderData: keepPreviousData,
  })
  // Re-fit the map when the filters change, not on every refetch while a
  // refresh streams in (that snapped the map back under the user's cursor).
  const mapFitKey = JSON.stringify(params)
  const facets = useQuery({ queryKey: ['property-facets', form.city], queryFn: () => api.propertyFacets(form.city || undefined) })
  const sources = useQuery({ queryKey: ['property-sources'], queryFn: () => api.sources({ kind: 'real_estate' }) })

  useEffect(() => () => collectionCleanup.current?.(), [])

  useEffect(() => setPage(0), [query])

  const startRefresh = () => {
    collectionCleanup.current?.()
    setRefreshing(true)
    setCollection({ label: `Preparing property search in ${form.city}`, detail: 'Connecting to the collection stream', sources: {}, done: false })
    collectionCleanup.current = streamPropertyCollection(criteria, form.sourceId ? Number(form.sourceId) : undefined, (event) => {
      if (event.type === 'progress') {
        setCollection((current) => current && { ...current, label: event.label, detail: event.detail })
      } else if (event.type === 'ai') {
        setCollection((current) => current && { ...current, label: event.label, detail: event.detail, ai: { available: event.available, provider: event.provider } })
      } else if (event.type === 'start') {
        setCollection((current) => current && {
          ...current,
          label: 'Collecting properties from portals',
          sources: Object.fromEntries(event.sources.map((source) => [source.slug, { name: source.name, status: 'searching', found: 0, new: 0, changed: 0 }])),
        })
      } else if (event.type === 'source') {
        setCollection((current) => current && {
          ...current,
          sources: {
            ...current.sources,
            [event.source]: {
              name: current.sources[event.source]?.name ?? event.source,
              status: event.status === 'error' || event.status === 'blocked' || event.error ? 'error' : event.status === 'degraded' ? 'degraded' : 'done',
              found: event.found,
              new: event.new,
              changed: event.changed,
              ...(event.error ? { error: event.error } : {}),
            },
          },
        })
        client.invalidateQueries({ queryKey: ['property'] })
        client.invalidateQueries({ queryKey: ['property-facets'] })
      } else if (event.type === 'done') {
        setRefreshing(false)
        setCollection((current) => current && { ...current, label: 'Property refresh complete', detail: `${event.found} listings checked · ${event.new} new · ${event.changed} changed`, done: true, totals: event })
        client.invalidateQueries({ queryKey: ['property'] })
        client.invalidateQueries({ queryKey: ['property-facets'] })
        toast(`Property refresh complete: ${event.new} new listings`)
      } else if (event.type === 'error') {
        setRefreshing(false)
        setCollection((current) => current && { ...current, label: 'Property refresh stopped', detail: event.error, done: true })
        toast(event.error, 'error')
      }
    })
  }
  const save = useMutation({
    mutationFn: () => api.createWatch({
      type: 'real_estate',
      name: [form.city || 'All collected cities', form.districts.join(', '), form.propertyType ? PROPERTY_LABELS[form.propertyType] : '', form.hasWater ? 'water' : '', form.hasElectricity ? 'electricity' : '', form.maxPrice ? `≤ €${form.maxPrice}` : ''].filter(Boolean).join(' · '),
      source_ids: form.sourceId ? [Number(form.sourceId)] : [], criteria, check_interval_minutes: 60,
    }),
    onSuccess: () => toast('Property watch created; it will search the selected property sources every hour'),
    onError: (error) => toast(error instanceof Error ? error.message : 'Could not create property watch', 'error'),
  })
  const sourceMap = useMemo(() => new Map((sources.data ?? []).map((source) => [source.id, source])), [sources.data])
  const activeFilters = Object.entries(form).filter(([key, value]) => (Array.isArray(value) ? value.length > 0 : Boolean(value)) && key !== 'sort').length

  return (
    <>
      <PageHeader
        title="Property"
        description="Browse collected listings or choose a city and fetch fresh results from every enabled property portal."
        actions={<div className="flex gap-2">
          <Button loading={refreshing} disabled={!form.city || refreshing} onClick={startRefresh} title={!form.city ? 'Choose a city first' : undefined}><RefreshCw size={15} /> Refresh sources</Button>
          <Button variant="primary" loading={save.isPending} onClick={() => save.mutate()}><BellPlus size={15} /> Track criteria</Button>
        </div>}
      />

      <section className="surface mb-5 p-4">
        <div className="mb-3 flex items-center justify-between">
          <div className="flex items-center gap-2 text-sm font-medium"><SlidersHorizontal size={15} /> Filters {activeFilters > 0 && <Badge tone="accent">{activeFilters}</Badge>}</div>
          <Button variant="ghost" size="sm" disabled={!activeFilters} onClick={() => setForm(EMPTY)}><RotateCcw size={14} /> Reset</Button>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-6">
          <Select value={form.city} onChange={(event) => setForm((current) => ({ ...current, city: event.target.value, districts: [] }))} aria-label="City">
            <option value="">All collected cities</option>
            {facets.data?.cities.map((item) => <option key={item.value} value={item.value}>{item.value}{item.count ? ` (${item.count})` : ''}</option>)}
          </Select>
          <NeighbourhoodSelect
            disabled={!form.city || !facets.data?.districts.length}
            options={facets.data?.districts ?? []}
            selected={form.districts}
            onChange={(districts) => setForm((current) => ({ ...current, districts }))}
          />
          <Select value={form.propertyType} onChange={(event) => setForm((current) => ({ ...current, propertyType: event.target.value, hasWater: event.target.value === 'plot' && current.hasWater, hasElectricity: event.target.value === 'plot' && current.hasElectricity }))} aria-label="Property type">
            <option value="">Any property type</option>
            {facets.data?.property_types.map((item) => <option key={item.value} value={item.value}>{item.label ?? PROPERTY_LABELS[item.value] ?? item.value}</option>)}
          </Select>
          <Select value={form.sourceId} onChange={(event) => set('sourceId', event.target.value)} aria-label="Source">
            <option value="">All property sources</option>
            {sources.data?.map((source) => <option key={source.id} value={source.id}>{source.name}{source.enabled ? '' : ' (disabled)'}</option>)}
          </Select>
          <Input type="number" min="0" value={form.minPrice} onChange={(event) => set('minPrice', event.target.value)} placeholder="Min price €" aria-label="Minimum price" />
          <Input type="number" min="0" value={form.maxPrice} onChange={(event) => set('maxPrice', event.target.value)} placeholder="Max price €" aria-label="Maximum price" />
          <Input type="number" min="0" value={form.minArea} onChange={(event) => set('minArea', event.target.value)} placeholder="Min area m²" aria-label="Minimum area" />
          <Input type="number" min="0" value={form.maxArea} onChange={(event) => set('maxArea', event.target.value)} placeholder="Max area m²" aria-label="Maximum area" />
          <Select value={form.minRooms} onChange={(event) => set('minRooms', event.target.value)} aria-label="Minimum rooms"><option value="">Min rooms</option>{[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}{n === 5 ? '+' : ''}</option>)}</Select>
          <Select value={form.maxRooms} onChange={(event) => set('maxRooms', event.target.value)} aria-label="Maximum rooms"><option value="">Max rooms</option>{[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}{n === 5 ? '+' : ''}</option>)}</Select>
          <Input type="number" min="0" value={form.maxPpm} onChange={(event) => set('maxPpm', event.target.value)} placeholder="Max €/m²" aria-label="Maximum price per square metre" />
          <Select value={form.sort} onChange={(event) => set('sort', event.target.value)} aria-label="Sort"><option value="newest">Newest</option><option value="price_asc">Lowest price</option><option value="price_desc">Highest price</option><option value="ppm_asc">Lowest €/m²</option></Select>
          {form.propertyType === 'plot' && <div className="flex min-h-9.5 items-center gap-4 rounded-[var(--radius-control)] border border-[var(--border)] px-3 sm:col-span-2">
            <Checkbox checked={form.hasWater} onChange={(hasWater) => setForm((current) => ({ ...current, hasWater }))} label="Water available" />
            <Checkbox checked={form.hasElectricity} onChange={(hasElectricity) => setForm((current) => ({ ...current, hasElectricity }))} label="Electricity available" />
          </div>}
        </div>
        {!form.city && <p className="mt-3 text-xs faint">Choose any Bulgarian regional capital to refresh it. “All collected cities” shows data already saved by your watches.</p>}
      </section>

      {collection && <PropertyCollectionProgress progress={collection} />}

      {listings.isPending && <Skeleton className="h-96" />}
      {listings.error && <ErrorNote error={listings.error} />}
      {listings.data && <div className="mb-3 flex items-center justify-between text-xs muted"><span>{listings.data.length ? `Showing ${page * 100 + 1}–${page * 100 + listings.data.length}` : 'No listings on this page'}</span>{refreshing ? <span className="flex items-center gap-1.5"><RefreshCw size={12} className="animate-spin" /> Collecting fresh results…</span> : listings.isPlaceholderData && <span className="flex items-center gap-1.5"><RefreshCw size={12} className="animate-spin" /> Updating…</span>}</div>}
      {listings.data && !listings.data.length && <EmptyState icon={<Building2 size={24} />} title="No matching property listings" description={form.city ? 'Use Refresh sources to collect this city now, or loosen the filters.' : 'Choose a city and refresh the enabled property sources.'} />}
      {!!listings.data?.length && <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(380px,0.85fr)]">
        <div className={`space-y-3 transition-opacity ${listings.isPlaceholderData ? 'opacity-60' : ''}`}>{listings.data.map((listing) => <PropertyCard key={listing.id} listing={listing} source={sourceMap.get(listing.source_id)} onOpen={setSelected} />)}</div>
        <PropertyMap listings={listings.data} fitKey={mapFitKey} onSelect={setSelected} />
      </div>}
      {!!listings.data?.length && (page > 0 || listings.data.length === 100) && <div className="mt-5 flex justify-center gap-2">
        <Button disabled={page === 0} onClick={() => setPage((current) => Math.max(0, current - 1))}>Previous</Button>
        <Badge className="self-center">Page {page + 1}</Badge>
        <Button disabled={listings.data.length < 100} onClick={() => setPage((current) => current + 1)}>Next</Button>
      </div>}
      <ListingDetails listingId={selected} onClose={() => setSelected(null)} />
    </>
  )
}

function PropertyCollectionProgress({ progress }: { progress: CollectionProgress }) {
  const sources = Object.entries(progress.sources)
  const finished = sources.filter(([, source]) => source.status !== 'searching').length
  const percent = sources.length ? Math.round((finished / sources.length) * 100) : progress.done ? 100 : 5
  return <section className="surface mb-5 overflow-hidden" aria-live="polite" aria-label="Property collection progress">
    <div className="h-1 bg-[var(--bg-subtle)]"><div className="h-full bg-[var(--accent)] transition-[width] duration-500" style={{ width: `${percent}%` }} role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} /></div>
    <div className="p-4">
      <div className="flex items-start gap-3">
        <span className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-full bg-[var(--accent-soft)] text-[var(--accent)]"><BrainCircuit size={17} /></span>
        <div className="min-w-0 flex-1"><div className="flex flex-wrap items-center gap-2"><p className="text-sm font-medium">{progress.label}</p>{progress.ai && <Badge tone={progress.ai.available ? 'accent' : 'neutral'}>{progress.ai.available ? `${progress.ai.provider?.replace('_', ' ')} AI` : 'Rule-based fallback'}</Badge>}</div><p className="mt-0.5 text-xs muted">{progress.detail}</p></div>
        <span className="shrink-0 text-xs tnum muted">{sources.length ? `${finished}/${sources.length} portals` : 'Preparing'}</span>
      </div>
      {!!sources.length && <div className="mt-4 flex flex-wrap gap-2 border-t border-[var(--border)] pt-3">{sources.map(([slug, source]) => <span key={slug} title={source.error} className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-subtle)] px-2.5 py-1 text-xs">
        {source.status === 'done' ? <Check size={12} className="text-[var(--color-down)]" /> : source.status === 'error' || source.status === 'degraded' ? <AlertTriangle size={12} className="text-[var(--color-up)]" /> : <Circle size={10} className="animate-pulse text-[var(--accent)]" fill="currentColor" />}
        <span>{source.name}</span>{source.status !== 'searching' && <span className="faint tnum">{source.status === 'error' ? 'failed' : source.status === 'degraded' ? 'needs attention' : `${source.found} found · ${source.new} new`}</span>}
      </span>)}</div>}
    </div>
  </section>
}

function FitListings({ listings, fitKey }: { listings: Listing[]; fitKey: string }) {
  const map = useMap()
  const fitted = useRef<string | null>(null)
  useEffect(() => {
    if (fitted.current === fitKey || !listings.length) return
    fitted.current = fitKey
    const points = listings.map((listing) => [listing.lat!, listing.lon!] as [number, number])
    if (points.length === 1) map.setView(points[0], 14)
    else map.fitBounds(latLngBounds(points), { padding: [28, 28], maxZoom: 14 })
  }, [map, listings, fitKey])
  return null
}

const PropertyMap = memo(function PropertyMap({ listings, fitKey, onSelect }: { listings: Listing[]; fitKey: string; onSelect: (id: number) => void }) {
  const located = useMemo(() => listings.filter((listing) => listing.lat != null && listing.lon != null), [listings])
  return <section className="surface order-first overflow-hidden xl:sticky xl:top-6 xl:order-last">
    <div className="border-b border-[var(--border)] px-4 py-3"><h2 className="text-sm font-medium">Map · {located.length} located</h2></div>
    {located.length ? <MapContainer center={[42.7, 25.5]} zoom={7} scrollWheelZoom className="h-[420px] w-full xl:h-[calc(100vh-11rem)]">
      <TileLayer attribution='&copy; OpenStreetMap contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
      <FitListings listings={located} fitKey={fitKey} />
      {located.map((listing) => <CircleMarker key={listing.id} center={[listing.lat!, listing.lon!]} radius={9} pathOptions={{ color: '#fff', weight: 2, fillColor: '#6d5dfc', fillOpacity: 0.95 }} eventHandlers={{ click: () => onSelect(listing.id) }}>
        <Popup><button type="button" className="max-w-56 text-left" onClick={() => onSelect(listing.id)}><strong>{money(listing.price_eur)}</strong>{listing.price_per_m2_eur ? ` · ${money(listing.price_per_m2_eur)}/m²` : ''}<br /><span>{listing.title}</span></button></Popup>
      </CircleMarker>)}
    </MapContainer> : <EmptyState icon={<MapPin size={22} />} title="No coordinates yet" description="Listings will appear here when a source provides coordinates or geocoding enriches them." />}
  </section>
})

function NeighbourhoodSelect({
  disabled,
  options,
  selected,
  onChange,
}: {
  disabled: boolean
  options: { value: string; count: number }[]
  selected: string[]
  onChange: (value: string[]) => void
}) {
  const toggle = (value: string) => onChange(selected.includes(value) ? selected.filter((item) => item !== value) : [...selected, value])
  return <details className="relative" onToggle={(event) => { if (disabled) event.currentTarget.removeAttribute('open') }}>
    <summary className={`flex h-9.5 cursor-pointer list-none items-center rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface)] px-3 text-sm ${disabled ? 'pointer-events-none opacity-45' : ''}`}>
      <span className="truncate">{selected.length ? `${selected.length} neighbourhood${selected.length === 1 ? '' : 's'} selected` : 'All neighbourhoods'}</span>
    </summary>
    <div className="absolute z-30 mt-1 max-h-72 w-full min-w-64 overflow-y-auto rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface)] p-2 shadow-lg">
      {selected.length > 0 && <button type="button" className="mb-2 w-full px-1 text-left text-xs text-[var(--accent)]" onClick={() => onChange([])}>Clear selection</button>}
      <div className="space-y-2">
        {options.map((item) => <Checkbox key={item.value} checked={selected.includes(item.value)} onChange={() => toggle(item.value)} label={`${item.value} (${item.count})`} />)}
      </div>
    </div>
  </details>
}

const PropertyCard = memo(function PropertyCard({ listing, source, onOpen }: { listing: Listing; source?: Source; onOpen: (id: number) => void }) {
  const image = listing.images[0]
  return <article className="surface flex cursor-pointer gap-4 overflow-hidden p-3 transition-colors hover:border-[var(--border-strong)]" onClick={() => onOpen(listing.id)}>
    <div className="h-28 w-32 shrink-0 overflow-hidden rounded-lg bg-[var(--bg-subtle)]">{image ? <img src={image} alt="" className="h-full w-full object-cover" loading="lazy" /> : <div className="grid h-full place-items-center faint"><Building2 size={22} /></div>}</div>
    <div className="min-w-0 flex-1"><div className="flex items-start justify-between gap-3"><div><div className="mb-1 flex gap-1.5">{source && <Badge>{source.name}</Badge>}{listing.property_type && <Badge>{PROPERTY_LABELS[listing.property_type] ?? listing.property_type}</Badge>}</div><h2 className="line-clamp-2 text-sm font-medium">{listing.title}</h2><p className="mt-1 flex items-center gap-1 text-xs faint"><MapPin size={11} />{[listing.city, listing.district].filter(Boolean).join(', ') || listing.location || 'Location unavailable'}</p></div><a href={listing.url} target="_blank" rel="noreferrer" aria-label="Open listing" onClick={(event) => event.stopPropagation()}><ExternalLink size={15} className="faint" /></a></div>
      <div className="mt-3 flex flex-wrap items-end gap-2"><strong className="mr-auto text-lg tnum">{money(listing.price_eur)}</strong>{listing.area_m2 && <Badge>{num(listing.area_m2)} m²</Badge>}{listing.rooms && <Badge>{listing.rooms} rooms</Badge>}{listing.floor != null && <Badge>floor {listing.floor}{listing.total_floors ? `/${listing.total_floors}` : ''}</Badge>}{listing.attrs.has_water === true && <Badge tone="down">Water</Badge>}{listing.attrs.has_electricity === true && <Badge tone="down">Electricity</Badge>}{listing.price_per_m2_eur && <Badge tone="accent">{money(listing.price_per_m2_eur)}/m²</Badge>}</div>
    </div>
  </article>
})

function ListingDetails({ listingId, onClose }: { listingId: number | null; onClose: () => void }) {
  const detail = useQuery({ queryKey: ['listing', listingId], queryFn: () => api.listing(listingId!), enabled: listingId != null })
  const listing = detail.data?.listing
  return <Modal open={listingId != null} onClose={onClose} title="Property details" wide>
    {detail.isPending && <Skeleton className="h-80" />}
    {detail.error && <ErrorNote error={detail.error} />}
    {listing && <div className="space-y-5">
      {listing.images[0] && <img src={listing.images[0]} alt="" className="h-64 w-full rounded-lg object-cover" />}
      <div><div className="flex items-start justify-between gap-4"><div><h3 className="text-lg font-semibold">{listing.title}</h3><p className="mt-1 text-sm muted">{listing.location || [listing.city, listing.district].filter(Boolean).join(', ')}</p></div><strong className="text-xl tnum">{money(listing.price_eur)}</strong></div>
        <div className="mt-3 flex flex-wrap gap-2">{detail.data?.source && <Badge>{detail.data.source.name}</Badge>}{listing.area_m2 && <Badge>{num(listing.area_m2)} m²</Badge>}{listing.rooms && <Badge>{listing.rooms} rooms</Badge>}{listing.year_built && <Badge>built {listing.year_built}</Badge>}{listing.attrs.has_water === true && <Badge tone="down">Water available</Badge>}{listing.attrs.has_electricity === true && <Badge tone="down">Electricity available</Badge>}{listing.price_per_m2_eur && <Badge tone="accent">{money(listing.price_per_m2_eur)}/m²</Badge>}{detail.data?.deal?.is_deal && <Badge tone="down">{num(detail.data.deal.discount_pct)}% below comparable</Badge>}</div>
      </div>
      {listing.description && <p className="max-h-40 overflow-y-auto whitespace-pre-line text-sm muted">{listing.description}</p>}
      <div><h4 className="mb-2 text-sm font-medium">Price history</h4><SimplePriceChart points={detail.data?.history ?? []} /></div>
      <a href={listing.url} target="_blank" rel="noreferrer"><Button variant="primary"><ExternalLink size={15} /> Open original listing</Button></a>
    </div>}
  </Modal>
}
