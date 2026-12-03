import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Building2, Package, Search, Send, Tag } from 'lucide-react'
import { Button, Checkbox, Input, Modal, Select, useToast } from '@/components/ui'
import { Chip, readableError, Section, TelegramWarning } from '@/components/watchParts'
import { api, ApiError } from '@/lib/api'
import type { Source, Watch } from '@/lib/api'
import { baseToTyped, currencySymbol, money, PROPERTY_LABELS, typedToBase } from '@/lib/format'
import { PropertyLocationFields } from '@/components/PropertyLocationFields'
import { useDebounced } from '@/lib/hooks'

export type WatchKind = 'search' | 'real_estate' | 'product'

/** Starting values for a new watch, e.g. the filters on the Property page. */
export type WatchDraft = {
  type: WatchKind
  name?: string
  query?: string
  product_id?: number
  product_title?: string
  source_ids?: number[]
  criteria?: Record<string, unknown>
  notify_on?: string
  target_price_eur?: number | null
  drop_threshold_pct?: number
  check_interval_minutes?: number
}

const CREATED: Record<WatchKind, string> = {
  search: 'Search watch created - see it under Watches',
  real_estate: 'Property watch created - see it under Watches',
  product: 'Product tracking started',
}
const INTERVALS: [number, string][] = [
  [30, '30 minutes'],
  [60, 'Hour'],
  [240, '4 hours'],
  [360, '6 hours'],
  [720, '12 hours'],
  [1440, 'Day'],
]
const BROAD = 50

const str = (value: unknown) => (value == null ? '' : String(value))
const numOrUndefined = (value: string) => (value.trim() === '' ? undefined : Number(value))
const words = (value: string) =>
  value
    .split(',')
    .map((w) => w.trim())
    .filter(Boolean)

/**
 * One modal for creating or editing search, property and product watches.
 * Promotion alerts have their own modal (PromoWatchModal) built from the same
 * parts; `onPromotion` lets the type switch hand over to it.
 */
export function WatchModal({
  open,
  onClose,
  watch,
  initial,
  allowTypeSwitch,
  onPromotion,
  onSaved,
}: {
  open: boolean
  onClose: () => void
  watch?: Watch
  initial?: WatchDraft
  allowTypeSwitch?: boolean
  onPromotion?: () => void
  onSaved?: (watch: Watch) => void
}) {
  if (!open) return null
  // Remount per watch/draft so the form always starts from the right values.
  return (
    <WatchForm
      key={watch?.id ?? `new-${initial?.type ?? 'search'}`}
      onClose={onClose}
      watch={watch}
      initial={initial}
      allowTypeSwitch={allowTypeSwitch && !watch}
      onPromotion={onPromotion}
      onSaved={onSaved}
    />
  )
}

function draftOf(watch: Watch | undefined, initial: WatchDraft | undefined): WatchDraft {
  if (!watch) return initial ?? { type: 'search' }
  return {
    type: watch.type as WatchKind,
    name: watch.name,
    query: watch.query ?? '',
    product_id: watch.product_id ?? undefined,
    source_ids: watch.source_ids,
    criteria: watch.criteria,
    notify_on: watch.notify_on,
    target_price_eur: watch.target_price_eur,
    drop_threshold_pct: watch.drop_threshold_pct,
    check_interval_minutes: watch.check_interval_minutes,
  }
}

function WatchForm({
  onClose,
  watch,
  initial,
  allowTypeSwitch,
  onPromotion,
  onSaved,
}: {
  onClose: () => void
  watch?: Watch
  initial?: WatchDraft
  allowTypeSwitch?: boolean
  onPromotion?: () => void
  onSaved?: (watch: Watch) => void
}) {
  const toast = useToast()
  const client = useQueryClient()
  const [start] = useState(() => draftOf(watch, initial))
  const c = start.criteria ?? {}

  const [type, setType] = useState<WatchKind>(start.type)
  const [name, setName] = useState(watch ? watch.name : (start.name ?? ''))
  const [query, setQuery] = useState(start.query ?? '')
  // Property filters
  const [region, setRegion] = useState(str(c.region))
  const [city, setCity] = useState(str(c.city))
  const [districts, setDistricts] = useState<string[]>((c.districts as string[] | undefined) ?? [])
  const [propertyTypes, setPropertyTypes] = useState<string[]>(() => {
    const many = (c.property_types as string[] | undefined) ?? []
    return c.property_type && !many.includes(String(c.property_type))
      ? [String(c.property_type), ...many]
      : many
  })
  const toggleType = (value: string) =>
    setPropertyTypes((current) =>
      current.includes(value) ? current.filter((t) => t !== value) : [...current, value],
    )
  const forLand = propertyTypes.length > 0 && propertyTypes.every((t) => t === 'plot' || t === 'land')
  const [minArea, setMinArea] = useState(str(c.min_area_m2))
  const [maxArea, setMaxArea] = useState(str(c.max_area_m2))
  const [minRooms, setMinRooms] = useState(str(c.min_rooms))
  const [maxRooms, setMaxRooms] = useState(str(c.max_rooms))
  const [maxPpm, setMaxPpm] = useState(baseToTyped(c.max_price_per_m2_eur))
  const [hasWater, setHasWater] = useState(Boolean(c.has_water))
  const [hasElectricity, setHasElectricity] = useState(Boolean(c.has_electricity))
  // Shared filters
  const [minPrice, setMinPrice] = useState(baseToTyped(c.min_price_eur))
  const [maxPrice, setMaxPrice] = useState(baseToTyped(c.max_price_eur))
  const [excludeWords, setExcludeWords] = useState(
    ((c.exclude_words as string[] | undefined) ?? []).join(', '),
  )
  const [excludeSellers, setExcludeSellers] = useState(
    ((c.exclude_sellers as string[] | undefined) ?? []).join(', '),
  )
  // null = every eligible source, including ones enabled later
  const [sourceIds, setSourceIds] = useState<number[] | null>(
    start.source_ids?.length ? start.source_ids : null,
  )
  // Alerts
  const [notifyOn, setNotifyOn] = useState(start.notify_on ?? 'any_drop')
  const [target, setTarget] = useState(baseToTyped(start.target_price_eur))
  const [threshold, setThreshold] = useState(str(start.drop_threshold_pct ?? 5))
  const [interval, setInterval] = useState(
    String(start.check_interval_minutes ?? (start.type === 'product' ? 240 : 60)),
  )
  const [instant, setInstant] = useState(watch?.notify_instant ?? true)
  const [digest, setDigest] = useState(watch?.include_in_digest ?? true)
  const [sendExisting, setSendExisting] = useState(true)

  const sources = useQuery({
    queryKey: ['sources', 'enabled'],
    queryFn: () => api.sources({ enabled: true }),
    staleTime: 300_000,
  })
  const facets = useQuery({
    queryKey: ['property-facets', city, region],
    queryFn: () => api.propertyFacets(city || undefined, region || undefined),
    enabled: type === 'real_estate',
    staleTime: 300_000,
  })
  const eligible = useMemo(
    () =>
      (sources.data ?? []).filter((s: Source) =>
        type === 'real_estate' ? s.kind === 'real_estate' : s.kind !== 'real_estate' && s.kind !== 'chain',
      ),
    [sources.data, type],
  )

  // Keep criteria keys this form does not edit (e.g. max_pages) so an edit never drops them.
  const shared = {
    min_price_eur: typedToBase(minPrice),
    max_price_eur: typedToBase(maxPrice),
    exclude_words: words(excludeWords),
    exclude_sellers: words(excludeSellers),
  }
  const criteria: Record<string, unknown> =
    type === 'product'
      ? {}
      : type === 'search'
        ? { ...c, ...shared }
        : {
            max_pages: 3,
            limit: 100,
            ...c,
            ...shared,
            kind: 'real_estate',
            region: region || undefined,
            city: city || undefined,
            districts,
            property_type: undefined,
            property_types: propertyTypes,
            min_area_m2: numOrUndefined(minArea),
            max_area_m2: numOrUndefined(maxArea),
            min_rooms: numOrUndefined(minRooms),
            max_rooms: numOrUndefined(maxRooms),
            max_price_per_m2_eur: typedToBase(maxPpm),
            has_water: forLand && hasWater,
            has_electricity: forLand && hasElectricity,
          }

  const suggestedName =
    type === 'product'
      ? (start.product_title ?? watch?.name ?? 'Product')
      : type === 'search'
        ? query.trim()
        : [
            [city, region].filter(Boolean).join(', ') || 'All regions',
            districts.length > 2 ? `${districts.length} neighbourhoods` : districts.join(', '),
            propertyTypes.length > 2
              ? `${propertyTypes.length} property types`
              : propertyTypes.map((t) => PROPERTY_LABELS[t] ?? t).join(', '),
            minRooms ? `${minRooms}+ rooms` : '',
            maxPrice ? `≤ ${money(Number(maxPrice))}` : '',
          ]
            .filter(Boolean)
            .join(' · ')

  const body = {
    type,
    query: type === 'search' ? query.trim() || undefined : undefined,
    product_id: type === 'product' ? start.product_id : undefined,
    source_ids: sourceIds ?? [],
    criteria,
    notify_on: type === 'product' ? notifyOn : 'any_drop',
    target_price_eur: type === 'product' ? (typedToBase(target) ?? null) : null,
    drop_threshold_pct: Number(threshold) || 0,
    check_interval_minutes: Number(interval),
  }
  // Debounce the serialised body: a string settles, a fresh object never would.
  const previewKey = useDebounced(JSON.stringify(body))
  const canPreview = type !== 'search' || !!query.trim()
  const preview = useQuery({
    queryKey: ['watch-preview', previewKey],
    queryFn: () => api.previewWatch(JSON.parse(previewKey) as Record<string, unknown>),
    enabled: canPreview,
    retry: false,
  })

  const save = useMutation({
    mutationFn: () => {
      const common: Record<string, unknown> = {
        ...body,
        name: name.trim() || suggestedName || undefined,
        notify_instant: instant,
        include_in_digest: digest,
      }
      if (watch) {
        delete common.type
        delete common.product_id
        return api.updateWatch(watch.id, common)
      }
      return api.createWatch({ ...common, send_existing: type !== 'product' && sendExisting })
    },
    onSuccess: (saved) => {
      void client.invalidateQueries({ queryKey: ['watches'] })
      toast(watch ? 'Watch updated' : CREATED[type])
      onSaved?.(saved)
      onClose()
    },
    onError: (error) =>
      toast(error instanceof ApiError ? readableError(error.message) : 'Could not save the watch', 'error'),
  })

  const toggleSource = (id: number) =>
    setSourceIds((current) => {
      const base = current ?? eligible.map((s) => s.id)
      const next = base.includes(id) ? base.filter((x) => x !== id) : [...base, id]
      return next.length === eligible.length ? null : next
    })
  const toggleDistrict = (value: string) =>
    setDistricts((current) =>
      current.includes(value) ? current.filter((d) => d !== value) : [...current, value],
    )
  const known = (facets.data?.districts ?? []).map((d) => d.value)
  const districtOptions = [...districts.filter((d) => !known.includes(d)), ...known]
  const intervals = INTERVALS.some(([m]) => String(m) === interval)
    ? INTERVALS
    : [...INTERVALS, [Number(interval), `${interval} minutes`] as [number, string]]
  const invalid =
    (type === 'search' && !query.trim()) ||
    (type === 'product' && notifyOn === 'below_target' && !target) ||
    sourceIds?.length === 0
  const noun = type === 'real_estate' ? 'listing' : type === 'product' ? 'offer' : 'item'
  const intervalSelect = (
    <label className="space-y-1.5">
      <span className="text-sm font-medium">Check every</span>
      <Select value={interval} onChange={(event) => setInterval(event.target.value)}>
        {intervals.map(([m, label]) => (
          <option key={m} value={m}>
            {label}
          </option>
        ))}
      </Select>
    </label>
  )

  const title = watch
    ? `Edit “${watch.name}”`
    : type === 'product'
      ? 'Track product'
      : type === 'real_estate'
        ? 'New property watch'
        : 'New search watch'
  return (
    <Modal open onClose={onClose} title={title} wide>
      <form
        className="space-y-5"
        onSubmit={(event) => {
          event.preventDefault()
          save.mutate()
        }}
      >
        {allowTypeSwitch && (
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="What to watch">
            <Chip
              active={type === 'search'}
              onClick={() => {
                setType('search')
                setSourceIds(null)
              }}
            >
              <Search size={12} /> Products & second-hand
            </Chip>
            <Chip
              active={type === 'real_estate'}
              onClick={() => {
                setType('real_estate')
                setSourceIds(null)
              }}
            >
              <Building2 size={12} /> Property
            </Chip>
            {onPromotion && (
              <Chip active={false} onClick={onPromotion}>
                <Tag size={12} /> Store promotions
              </Chip>
            )}
          </div>
        )}

        {type === 'search' && (
          <Section
            title="What to look for"
            hint="Alerts fire only for the same model and variant - “RTX 3090 24GB” will not match an RTX 3090 Ti or a 12GB card."
          >
            <Input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="ThinkPad T14 Gen 4, RTX 3090 24GB…"
              autoFocus={!watch && !query}
              required
              aria-label="Search query"
            />
          </Section>
        )}

        {type === 'product' && (
          <Section title="Product">
            <p className="flex items-center gap-2 text-sm">
              <Package size={15} className="faint" /> {start.product_title ?? watch?.name}
            </p>
          </Section>
        )}

        {type === 'real_estate' && (
          <>
            <Section
              title="Where"
              hint="Choose a region, then choose or enter a town or village. Leave the settlement empty for the whole region."
            >
              <div className="grid gap-3">
                <PropertyLocationFields
                  region={region}
                  city={city}
                  cities={facets.data?.cities ?? []}
                  onChange={(nextRegion, nextCity) => {
                    setRegion(nextRegion)
                    setCity(nextCity)
                    setDistricts([])
                  }}
                />
              </div>
              <div className="flex flex-wrap gap-1.5" role="group" aria-label="Property types">
                <Chip active={!propertyTypes.length} onClick={() => setPropertyTypes([])}>
                  Any type
                </Chip>
                {[
                  ...Object.keys(PROPERTY_LABELS),
                  ...propertyTypes.filter((t) => !(t in PROPERTY_LABELS)),
                ].map((value) => (
                  <Chip key={value} active={propertyTypes.includes(value)} onClick={() => toggleType(value)}>
                    {PROPERTY_LABELS[value] ?? value}
                  </Chip>
                ))}
              </div>
              {city && districtOptions.length > 0 && (
                <div
                  className="max-h-36 overflow-y-auto rounded-[var(--radius-control)] border border-[var(--border)] p-2"
                  aria-label="Neighbourhoods"
                >
                  <div className="flex flex-wrap gap-1.5">
                    {districtOptions.map((d) => (
                      <Chip key={d} active={districts.includes(d)} onClick={() => toggleDistrict(d)}>
                        {d}
                      </Chip>
                    ))}
                  </div>
                </div>
              )}
              {districts.length > 0 && (
                <p className="text-xs faint">
                  {districts.length} selected ·{' '}
                  <button type="button" className="text-[var(--accent)]" onClick={() => setDistricts([])}>
                    clear
                  </button>
                </p>
              )}
            </Section>
            <Section title="Filters" hint="Empty fields are not filtered on.">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <NumberField
                  label={`Min price (${currencySymbol()})`}
                  value={minPrice}
                  onChange={setMinPrice}
                />
                <NumberField
                  label={`Max price (${currencySymbol()})`}
                  value={maxPrice}
                  onChange={setMaxPrice}
                />
                <NumberField label="Min area (m²)" value={minArea} onChange={setMinArea} />
                <NumberField label="Max area (m²)" value={maxArea} onChange={setMaxArea} />
                <NumberField label="Min rooms" value={minRooms} onChange={setMinRooms} />
                <NumberField label="Max rooms" value={maxRooms} onChange={setMaxRooms} />
                <NumberField label={`Max ${currencySymbol()}/m²`} value={maxPpm} onChange={setMaxPpm} />
              </div>
              {forLand && (
                <div className="flex flex-wrap gap-4">
                  <Checkbox checked={hasWater} onChange={setHasWater} label="Water available" />
                  <Checkbox
                    checked={hasElectricity}
                    onChange={setHasElectricity}
                    label="Electricity available"
                  />
                </div>
              )}
              <TextField
                label="Leave out listings mentioning"
                value={excludeWords}
                onChange={setExcludeWords}
                placeholder="needs renovation, agency"
              />
            </Section>
          </>
        )}

        {type === 'search' && (
          <Section title="Filters" hint="Empty fields are not filtered on.">
            <div className="grid grid-cols-2 gap-3">
              <NumberField
                label={`Min price (${currencySymbol()})`}
                value={minPrice}
                onChange={setMinPrice}
              />
              <NumberField
                label={`Max price (${currencySymbol()})`}
                value={maxPrice}
                onChange={setMaxPrice}
              />
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <TextField
                label="Leave out words"
                value={excludeWords}
                onChange={setExcludeWords}
                placeholder="broken, parts, box only"
              />
              <TextField
                label="Leave out sellers"
                value={excludeSellers}
                onChange={setExcludeSellers}
                placeholder="seller name"
              />
            </div>
          </Section>
        )}

        <Section
          title={type === 'real_estate' ? 'Property sites' : 'Shops and sites'}
          hint="All of them by default, including ones you enable later."
        >
          <div className="flex flex-wrap gap-1.5">
            <Chip active={sourceIds === null} onClick={() => setSourceIds(null)}>
              All
            </Chip>
            {eligible.map((s) => (
              <Chip
                key={s.id}
                active={sourceIds === null || sourceIds.includes(s.id)}
                onClick={() => toggleSource(s.id)}
              >
                {s.name}
              </Chip>
            ))}
            {sources.isPending && <span className="text-xs faint">Loading…</span>}
          </div>
        </Section>

        <Section title="When to message me">
          {type === 'product' ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="space-y-1.5">
                <span className="text-sm font-medium">Notify when</span>
                <Select value={notifyOn} onChange={(event) => setNotifyOn(event.target.value)}>
                  <option value="any_drop">The price drops</option>
                  <option value="below_target">It reaches my target</option>
                  <option value="restock">It is back in stock</option>
                </Select>
              </label>
              <NumberField
                label={`Target price (${currencySymbol()})`}
                value={target}
                onChange={setTarget}
                required={notifyOn === 'below_target'}
              />
              <NumberField label="Minimum drop (%)" value={threshold} onChange={setThreshold} max={100} />
              {intervalSelect}
            </div>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2">
              <NumberField
                label="Also on price drops of at least (%)"
                value={threshold}
                onChange={setThreshold}
                max={100}
              />
              {intervalSelect}
            </div>
          )}
          <div className="flex flex-wrap gap-x-5 gap-y-2 pt-1">
            <Checkbox checked={instant} onChange={setInstant} label="Message me right away" />
            <Checkbox checked={digest} onChange={setDigest} label="Include in the daily digest" />
            {!watch && type !== 'product' && (
              <Checkbox
                checked={sendExisting}
                onChange={setSendExisting}
                label="Also send what already matches (up to 10)"
              />
            )}
          </div>
        </Section>

        <div
          className="rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--bg-subtle)] p-3 text-sm"
          aria-live="polite"
        >
          {!canPreview ? (
            <p className="muted">Type what to look for to see what would match.</p>
          ) : preview.isPending ? (
            <p className="muted">Checking what PriceWatch already has…</p>
          ) : preview.error ? (
            <p className="text-[var(--color-up)]">{readableError(preview.error.message)}</p>
          ) : (
            <>
              <p>
                <strong className="tnum">
                  {preview.data?.more ? `${preview.data.total}+` : (preview.data?.total ?? 0)}
                </strong>{' '}
                stored {noun}
                {preview.data?.total === 1 ? '' : 's'} match right now.{' '}
                <span className="muted">
                  New ones are messaged as they are found; several at once arrive as one list.
                </span>
              </p>
              {!!preview.data?.items?.length && (
                <ul className="mt-2 space-y-1">
                  {preview.data.items.slice(0, 4).map((item) => (
                    <li key={`${item.kind}-${item.id}`} className="flex items-center gap-2 text-xs">
                      <a
                        href={item.url}
                        target="_blank"
                        rel="noreferrer"
                        className="min-w-0 flex-1 truncate hover:underline"
                      >
                        {item.title}
                      </a>
                      <span className="hidden shrink-0 faint sm:inline">{item.source_name}</span>
                      <span className="shrink-0 tnum">{money(item.price_eur)}</span>
                    </li>
                  ))}
                </ul>
              )}
              {(preview.data?.total ?? 0) >= BROAD && type !== 'product' && (
                <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">
                  That is a lot of matches - add a neighbourhood, a price limit or a type to keep alerts
                  useful.
                </p>
              )}
            </>
          )}
        </div>

        <TelegramWarning />

        <TextField
          label="Name"
          optional
          value={name}
          onChange={setName}
          placeholder={suggestedName || 'e.g. Cheap 3090'}
        />

        <div className="sticky bottom-0 flex flex-wrap justify-end gap-2 border-t bg-[var(--surface)] py-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={save.isPending} disabled={invalid}>
            <Send size={14} />{' '}
            {watch ? 'Save changes' : type === 'product' ? 'Start tracking' : 'Create watch'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}

function NumberField({
  label,
  value,
  onChange,
  required,
  max,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  required?: boolean
  max?: number
}) {
  return (
    <label className="space-y-1.5">
      <span className="text-sm font-medium">{label}</span>
      <Input
        type="number"
        inputMode="decimal"
        min="0"
        max={max}
        step="any"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        required={required}
      />
    </label>
  )
}

function TextField({
  label,
  value,
  onChange,
  placeholder,
  optional,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  placeholder?: string
  optional?: boolean
}) {
  return (
    <label className="block space-y-1.5">
      <span className="text-sm font-medium">
        {label}
        {optional && <span className="faint"> (optional)</span>}
      </span>
      <Input
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        maxLength={256}
      />
    </label>
  )
}
