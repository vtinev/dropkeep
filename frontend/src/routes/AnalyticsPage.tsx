import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { BarChart3, Building2 } from 'lucide-react'
import { PageHeader } from '@/components/Layout'
import { DistrictBars, TrendChart } from '@/components/PriceChart'
import { Badge, EmptyState, ErrorNote, Select, Skeleton, Stat } from '@/components/ui'
import { api } from '@/lib/api'
import { currencySymbol, money, PROPERTY_LABELS } from '@/lib/format'

export function AnalyticsPage() {
  const [city, setCity] = useState('')
  const [district, setDistrict] = useState('')
  const [propertyType, setPropertyType] = useState('')
  const [rooms, setRooms] = useState('')
  const [range, setRange] = useState('1y')
  const overview = useQuery({ queryKey: ['overview'], queryFn: api.overview })
  const facets = useQuery({
    queryKey: ['analytics-facets', city],
    queryFn: () => api.propertyFacets(city || undefined),
  })
  const trendParams = {
    city: city || undefined,
    district: district || undefined,
    property_type: propertyType || undefined,
    rooms: rooms || undefined,
    range,
    granularity: range === '1m' || range === '3m' ? 'week' : 'month',
  }
  const trend = useQuery({
    queryKey: ['real-estate-trend', trendParams],
    queryFn: () => api.realEstateTrend(trendParams),
  })
  const districts = useQuery({
    queryKey: ['district-stats', city],
    queryFn: () => api.districts(city || undefined),
  })
  const deals = useQuery({
    queryKey: ['analytics-deals'],
    queryFn: () => api.deals({ hours: 168, limit: 8 }),
  })

  return (
    <>
      <PageHeader
        title="Analytics"
        description="Observed prices, with each listing counted once per period. Segment filters use current listing details; historical price per m² requires a recorded area."
      />
      {overview.isPending ? (
        <Skeleton className="mb-5 h-24" />
      ) : overview.error ? (
        <ErrorNote error={overview.error} />
      ) : (
        overview.data && (
          <div className="mb-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <Stat
              label="Canonical products"
              value={overview.data.products}
              sub={`${overview.data.offers} source offers`}
            />
            <Stat
              label="Property listings"
              value={overview.data.real_estate}
              sub={`${overview.data.new_last_24h} new today`}
            />
            <Stat
              label="Price observations"
              value={overview.data.price_points}
              sub="Historical data points"
            />
            <Stat
              label="Enabled sources"
              value={overview.data.sources_enabled}
              sub={
                overview.data.sources_attention
                  ? `${overview.data.sources_attention} need attention`
                  : 'All healthy'
              }
            />
          </div>
        )
      )}

      <section className="surface mb-5 p-4">
        <div className="mb-3 flex items-center gap-2 text-sm font-medium">
          <Building2 size={15} /> Property market explorer
        </div>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <Select
            value={city}
            onChange={(event) => {
              setCity(event.target.value)
              setDistrict('')
            }}
            aria-label="City"
          >
            <option value="">All collected cities</option>
            {facets.data?.cities.map((item) => (
              <option key={item.value} value={item.value}>
                {item.value}
                {item.count ? ` (${item.count})` : ''}
              </option>
            ))}
          </Select>
          <Select
            value={district}
            disabled={!city || !facets.data?.districts.length}
            onChange={(event) => setDistrict(event.target.value)}
            aria-label="District"
          >
            <option value="">All districts</option>
            {facets.data?.districts.map((item) => (
              <option key={item.value} value={item.value}>
                {item.value} ({item.count})
              </option>
            ))}
          </Select>
          <Select
            value={propertyType}
            onChange={(event) => setPropertyType(event.target.value)}
            aria-label="Property type"
          >
            <option value="">Any property type</option>
            {facets.data?.property_types.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label ?? PROPERTY_LABELS[item.value] ?? item.value}
              </option>
            ))}
          </Select>
          <Select value={rooms} onChange={(event) => setRooms(event.target.value)} aria-label="Rooms">
            <option value="">Any rooms</option>
            {[1, 2, 3, 4, 5].map((n) => (
              <option key={n} value={n}>
                {n}
                {n === 5 ? '+' : ''} rooms
              </option>
            ))}
          </Select>
          <Select value={range} onChange={(event) => setRange(event.target.value)} aria-label="Range">
            <option value="1m">Last month</option>
            <option value="3m">Last 3 months</option>
            <option value="6m">Last 6 months</option>
            <option value="1y">Last year</option>
            <option value="all">All time</option>
          </Select>
        </div>
      </section>

      {trend.error && <ErrorNote error={trend.error} />}
      <div className="mb-5 grid gap-4 xl:grid-cols-2">
        <section className="surface p-4">
          <div className="mb-4 flex items-center justify-between">
            <h2 className="text-sm font-medium">Median listing price</h2>
            {trend.data && <Badge>{trend.data.total} listings</Badge>}
          </div>
          {trend.isPending ? (
            <Skeleton className="h-64" />
          ) : (
            <TrendChart points={trend.data?.points ?? []} dataKey="median_price" label="Median price" />
          )}
        </section>
        <section className="surface p-4">
          <h2 className="mb-4 text-sm font-medium">Median price per m²</h2>
          {trend.isPending ? (
            <Skeleton className="h-64" />
          ) : (
            <TrendChart
              points={(trend.data?.points ?? []).filter((point) => point.median_price_per_m2 != null)}
              dataKey="median_price_per_m2"
              label={`Median ${currencySymbol()}/m²`}
              suffix="/m²"
            />
          )}
        </section>
      </div>
      <div className="grid gap-4 xl:grid-cols-[1.3fr_0.7fr]">
        <section className="surface p-4">
          <h2 className="mb-4 text-sm font-medium">District comparison{city ? ` · ${city}` : ''}</h2>
          {districts.isPending ? (
            <Skeleton className="h-80" />
          ) : (
            <DistrictBars data={(districts.data ?? []).slice(0, 15)} />
          )}
        </section>
        <section className="surface p-4">
          <h2 className="mb-4 text-sm font-medium">Recent deals</h2>
          {deals.isPending ? (
            <Skeleton className="h-80" />
          ) : deals.data?.length ? (
            <ol className="-mx-4 -mb-4 divide-y divide-[var(--border)] border-t border-[var(--border)]">
              {deals.data.map((deal, index) => (
                <li key={deal.listing_id}>
                  <a
                    href={deal.url}
                    target="_blank"
                    rel="noreferrer"
                    className="grid grid-cols-[1.5rem_minmax(0,1fr)_auto] items-baseline gap-x-3 px-4 py-2.5 transition-colors hover:bg-[var(--surface-hover)]"
                  >
                    <span className="tnum text-xs faint">{index + 1}</span>
                    <span className="line-clamp-2 text-sm">{deal.title}</span>
                    <span className="text-right">
                      <span className="tnum block text-sm font-medium">{money(deal.price_eur)}</span>
                      <span className="tnum block text-xs text-[var(--ok)]">
                        −{Math.round(deal.discount_pct)}% vs median
                      </span>
                    </span>
                  </a>
                </li>
              ))}
            </ol>
          ) : (
            <EmptyState
              icon={<BarChart3 size={22} />}
              title="No deals scored yet"
              description="Deal scores appear after comparable listings have accumulated."
            />
          )}
        </section>
      </div>
    </>
  )
}
