import type { ReactNode } from 'react'
import { LayoutGrid, Package } from 'lucide-react'
import { CATEGORY_ICONS } from '@/components/PromoWatchModal'
import { Skeleton } from '@/components/ui'
import { Chip } from '@/components/watchParts'
import type { PromoFacets } from '@/lib/api'
import { num } from '@/lib/format'
import { StoreDot } from '@/components/promotions/PromoCard'

const ChipRow = ({ label, children }: { label: string; children: ReactNode }) => (
  <div
    role="group"
    aria-label={label}
    className="-mx-4 flex gap-2 overflow-x-auto px-4 pb-1 sm:mx-0 sm:flex-wrap sm:overflow-visible sm:px-0 sm:pb-0"
  >
    {children}
  </div>
)

export function CategoryChips({
  facets,
  value,
  onChange,
}: {
  facets?: PromoFacets
  value: string
  onChange: (value: string) => void
}) {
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
          <Chip
            className="h-8 shrink-0 px-3 text-[13px]"
            key={category.key}
            active={value === category.key}
            onClick={() => onChange(value === category.key ? '' : category.key)}
          >
            <Icon size={14} /> {category.label} <span className="tnum opacity-70">{num(category.count)}</span>
          </Chip>
        )
      })}
    </ChipRow>
  )
}

export function StoreChips({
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
    .filter(
      (store) => (brochuresOnly ? store.has_brochures : store.has_offers) || selected.includes(store.slug),
    )
    .sort(
      (a, b) =>
        order.indexOf(a.segment) - order.indexOf(b.segment) ||
        b.count - a.count ||
        a.name.localeCompare(b.name),
    )
  if (!stores.length) return null
  const labels = Object.fromEntries(facets.segments.map((segment) => [segment.key, segment.label]))
  let lastSegment = ''
  return (
    <ChipRow label="Stores">
      <Chip className="h-8 shrink-0 px-3 text-[13px]" active={!selected.length} onClick={onClear}>
        All stores
      </Chip>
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
            <Chip
              className="h-8 shrink-0 px-3 text-[13px]"
              active={selected.includes(store.slug)}
              onClick={() => onToggle(store.slug)}
              title={
                brochuresOnly ? undefined : `${store.count} offers at ${store.name} with the current filters`
              }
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
