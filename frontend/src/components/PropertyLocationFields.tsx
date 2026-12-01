import { useId } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { Input, Select } from '@/components/ui'

export function PropertyLocationFields({
  region,
  city,
  cities,
  onChange,
}: {
  region: string
  city: string
  cities: { value: string }[]
  onChange: (region: string, city: string) => void
}) {
  const id = useId()
  const sources = useQuery({
    queryKey: ['sources', 'real_estate'],
    queryFn: () => api.sources({ kind: 'real_estate', enabled: true }),
  })
  const hasBulgarianSources = sources.data?.some((source) => source.country === 'BG') ?? false
  const regions = useQuery({
    queryKey: ['property-regions'],
    queryFn: () => api.propertyLocations(),
    staleTime: Infinity,
    enabled: hasBulgarianSources,
  })
  const locations = useQuery({
    queryKey: ['property-locations', region],
    queryFn: () => api.propertyLocations(region),
    enabled: Boolean(region),
    staleTime: 86_400_000,
    retry: false,
  })
  const choices = hasBulgarianSources && region ? (locations.data?.cities ?? []) : cities
  return (
    <>
      {hasBulgarianSources && (
        <Select value={region} onChange={(event) => onChange(event.target.value, '')} aria-label="Region">
          <option value="">All regions</option>
          {region && !regions.data?.regions.includes(region) && <option value={region}>{region}</option>}
          {regions.data?.regions.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </Select>
      )}
      <div>
        <Input
          list={id}
          value={city}
          onChange={(event) => onChange(region, event.target.value)}
          aria-label="City, town or village"
          placeholder={region ? 'All towns and villages' : 'Choose or enter a settlement'}
        />
        <datalist id={id}>
          {choices.map((item) => (
            <option key={item.value} value={item.value} />
          ))}
        </datalist>
        {locations.isFetching && (
          <p className="mt-1 text-xs faint" role="status">
            Loading towns and villages…
          </p>
        )}
        {locations.error && (
          <p className="mt-1 text-xs muted" role="status">
            Town list unavailable. Enter a settlement name or{' '}
            <button type="button" className="underline" onClick={() => locations.refetch()}>
              retry
            </button>
            .
          </p>
        )}
      </div>
    </>
  )
}
