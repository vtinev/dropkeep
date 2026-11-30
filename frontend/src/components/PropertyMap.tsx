import { memo, useEffect, useMemo, useRef, useState } from 'react'
import { divIcon, latLngBounds } from 'leaflet'
import type { DivIcon, Map as LeafletMap } from 'leaflet'
import { MapContainer, Marker, Popup, TileLayer, Tooltip, useMap, useMapEvents } from 'react-leaflet'
import { MapPin } from 'lucide-react'
import { EmptyState } from '@/components/ui'
import type { ListingMap, ListingMapGroup } from '@/lib/api'
import { money, num, PROPERTY_LABELS } from '@/lib/format'

/** Areas closer than this many screen pixels merge into one cluster. */
const CLUSTER_PX = 54
/** From this zoom every area keeps its own marker. */
const NO_CLUSTER_ZOOM = 15

export type Cluster = { id: string; groups: ListingMapGroup[]; count: number; lat: number; lon: number }

/** Greedy screen-space clustering: biggest areas claim their neighbours first. */
export function clusterGroups(
  map: Pick<LeafletMap, 'project'>,
  groups: ListingMapGroup[],
  zoom: number,
): Cluster[] {
  const radius = zoom >= NO_CLUSTER_ZOOM ? 0 : CLUSTER_PX
  const sorted = [...groups].sort((a, b) => b.count - a.count)
  const buckets: { x: number; y: number; groups: ListingMapGroup[] }[] = []
  for (const group of sorted) {
    const point = map.project([group.lat, group.lon], zoom)
    const bucket = radius ? buckets.find((b) => Math.hypot(b.x - point.x, b.y - point.y) < radius) : undefined
    if (bucket) bucket.groups.push(group)
    else buckets.push({ x: point.x, y: point.y, groups: [group] })
  }
  return buckets.map(({ groups: members }) => {
    const count = members.reduce((sum, g) => sum + g.count, 0)
    return {
      id: members
        .map((g) => g.key)
        .sort()
        .join('/'),
      groups: members,
      count,
      lat: members.reduce((sum, g) => sum + g.lat * g.count, 0) / count,
      lon: members.reduce((sum, g) => sum + g.lon * g.count, 0) / count,
    }
  })
}

/** "€265k", "€1.2M": short enough for a map label. */
export function compactPrice(value: number | null): string {
  if (value == null) return 'No price'
  if (value >= 1_000_000)
    return `€${(value / 1_000_000).toFixed(value >= 10_000_000 ? 0 : 1).replace(/\.0$/, '')}M`
  if (value >= 1_000) return `€${Math.round(value / 1_000)}k`
  return `€${Math.round(value)}`
}

const icons = new Map<string, DivIcon>()
function icon(kind: 'count' | 'price' | 'city', label: string): DivIcon {
  const key = `${kind}:${label}`
  let made = icons.get(key)
  if (!made) {
    const size =
      kind === 'price'
        ? ''
        : Number(label) >= 100
          ? ' pw-cluster-lg'
          : Number(label) >= 10
            ? ' pw-cluster-md'
            : ''
    made = divIcon({
      className: 'pw-marker',
      iconSize: [0, 0],
      html: `<span class="${kind === 'price' ? 'pw-price' : `pw-cluster${size}${kind === 'city' ? ' pw-cluster-city' : ''}`}">${label}</span>`,
    })
    icons.set(key, made)
  }
  return made
}

const areaName = (group: ListingMapGroup) => group.area ?? `${group.city} (no neighbourhood given)`

type Handlers = { onSelect: (id: number) => void; onShowArea: (group: ListingMapGroup) => void }

function Clusters({ groups, onSelect, onShowArea }: { groups: ListingMapGroup[] } & Handlers) {
  const map = useMap()
  const [zoom, setZoom] = useState(() => map.getZoom())
  useMapEvents({ zoomend: () => setZoom(map.getZoom()) })
  const clusters = useMemo(() => clusterGroups(map, groups, zoom), [map, groups, zoom])

  return (
    <>
      {clusters.map((cluster) => {
        const position: [number, number] = [cluster.lat, cluster.lon]
        const [only] = cluster.groups
        if (cluster.count === 1) {
          const item = only.items[0]
          return (
            <Marker
              key={cluster.id}
              position={position}
              icon={icon('price', compactPrice(item?.price_eur ?? null))}
              eventHandlers={{ click: () => item && onSelect(item.id) }}
            >
              <Tooltip direction="top" offset={[0, -14]}>
                {areaName(only)}
                {item?.title ? ` · ${item.title.slice(0, 60)}` : ''}
              </Tooltip>
            </Marker>
          )
        }
        if (cluster.groups.length > 1) {
          const zoomIn = () => {
            const bounds = latLngBounds(cluster.groups.map((g) => [g.lat, g.lon] as [number, number]))
            map.fitBounds(bounds.pad(0.3), { maxZoom: Math.max(map.getZoom() + 2, NO_CLUSTER_ZOOM - 1) })
          }
          const names = cluster.groups.slice(0, 4).map(areaName).join(', ')
          return (
            <Marker
              key={cluster.id}
              position={position}
              icon={icon('count', String(cluster.count))}
              eventHandlers={{ click: zoomIn }}
            >
              <Tooltip direction="top" offset={[0, -18]}>
                {names}
                {cluster.groups.length > 4 ? ` and ${cluster.groups.length - 4} more` : ''} · click to zoom in
              </Tooltip>
            </Marker>
          )
        }
        return (
          <Marker
            key={cluster.id}
            position={position}
            icon={icon(only.precision === 'city' ? 'city' : 'count', String(cluster.count))}
          >
            <Tooltip direction="top" offset={[0, -18]}>
              {areaName(only)} · {cluster.count} listings
            </Tooltip>
            <Popup minWidth={240} maxWidth={300}>
              <AreaPopup group={only} onSelect={onSelect} onShowArea={onShowArea} />
            </Popup>
          </Marker>
        )
      })}
    </>
  )
}

function AreaPopup({ group, onSelect, onShowArea }: { group: ListingMapGroup } & Handlers) {
  const range =
    group.min_price != null && group.max_price != null && group.min_price !== group.max_price
      ? `${compactPrice(group.min_price)} - ${compactPrice(group.max_price)}`
      : compactPrice(group.min_price)
  return (
    <div className="space-y-2 text-[13px]">
      <div>
        <p className="font-semibold">{areaName(group)}</p>
        <p className="faint">
          {group.count} listings · {range}
        </p>
        {group.precision === 'city' && (
          <p className="mt-1 text-xs muted">These adverts only name the city, so they sit at its centre.</p>
        )}
      </div>
      <ul className="max-h-56 space-y-1 overflow-y-auto">
        {group.items.map((item) => (
          <li key={item.id}>
            <button
              type="button"
              className="w-full rounded px-1.5 py-1 text-left hover:bg-[var(--surface-hover)]"
              onClick={() => onSelect(item.id)}
            >
              <span className="flex justify-between gap-2">
                <strong className="tnum">{money(item.price_eur)}</strong>
                <span className="faint">
                  {[
                    item.property_type && (PROPERTY_LABELS[item.property_type] ?? item.property_type),
                    item.area_m2 && `${num(item.area_m2)} m²`,
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
              </span>
              <span className="line-clamp-1 muted">{item.title}</span>
            </button>
          </li>
        ))}
      </ul>
      {group.districts.length > 0 && (
        <button
          type="button"
          className="text-xs font-medium text-[var(--accent)]"
          onClick={() => onShowArea(group)}
        >
          {group.count > group.items.length
            ? `Show all ${group.count} in the list`
            : 'Show only this area in the list'}
        </button>
      )}
    </div>
  )
}

function FitGroups({ groups, fitKey }: { groups: ListingMapGroup[]; fitKey: string }) {
  const map = useMap()
  const fitted = useRef<string | null>(null)
  useEffect(() => {
    if (fitted.current === fitKey || !groups.length) return
    fitted.current = fitKey
    // Frame the neighbourhoods; city-centre fallbacks only when nothing else exists.
    const precise = groups.filter((g) => g.precision === 'area')
    const points = (precise.length ? precise : groups).map((g) => [g.lat, g.lon] as [number, number])
    if (points.length === 1) map.setView(points[0], 13)
    else map.fitBounds(latLngBounds(points), { padding: [32, 32], maxZoom: 14 })
  }, [map, groups, fitKey])
  return null
}

export const PropertyMap = memo(function PropertyMap({
  data,
  loading,
  fitKey,
  onSelect,
  onShowArea,
}: { data?: ListingMap; loading: boolean; fitKey: string } & Handlers) {
  const groups = data?.groups ?? []
  const unplaced = data ? data.total - data.placed : 0
  return (
    <section className="surface order-first overflow-hidden xl:sticky xl:top-6 xl:order-last">
      <div className="border-b border-[var(--border)] px-4 py-3">
        <h2 className="text-sm font-medium">
          Map · {data ? `${num(data.placed)} listings in ${groups.length} areas` : loading ? 'loading…' : ''}
        </h2>
        <p className="mt-0.5 text-xs faint">
          Placed by the neighbourhood each advert names, not the exact address.
          {unplaced > 0 ? ` ${num(unplaced)} outside the supported cities are left off.` : ''}
        </p>
      </div>
      {groups.length ? (
        <MapContainer
          center={[42.7, 25.5]}
          zoom={7}
          scrollWheelZoom
          className="h-[420px] w-full xl:h-[calc(100vh-12rem)]"
        >
          <TileLayer
            className="pw-tiles"
            referrerPolicy="strict-origin-when-cross-origin"
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
            maxZoom={19}
          />
          <FitGroups groups={groups} fitKey={fitKey} />
          <Clusters groups={groups} onSelect={onSelect} onShowArea={onShowArea} />
        </MapContainer>
      ) : (
        <EmptyState
          icon={<MapPin size={22} />}
          title={loading ? 'Loading map…' : 'Nothing to place on the map'}
          description="Listings appear here when their advert names a city or neighbourhood PriceWatch knows."
        />
      )}
    </section>
  )
})
