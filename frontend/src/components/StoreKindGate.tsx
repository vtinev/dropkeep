import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Radio } from 'lucide-react'
import { Button, EmptyState } from './ui'
import { api } from '@/lib/api'
import { useRouter } from '@/lib/router'

/** Pages that only make sense once a store of the given kind is installed. */
const PAGE_STORE_KIND: Record<string, { kind: string; noun: string }> = {
  '/property': { kind: 'real_estate', noun: 'property listing site' },
  '/promotions': { kind: 'chain', noun: 'store with promotions or brochures' },
}

/** Returns whether a menu page applies to the installed stores; true while loading. */
export function usePageAvailability() {
  const sources = useQuery({ queryKey: ['sources-health'], queryFn: api.sourcesHealth })
  return (to: string) => {
    const requirement = PAGE_STORE_KIND[to]
    if (!requirement || !sources.data) return true
    return sources.data.some((source) => source.kind === requirement.kind)
  }
}

/** Shows a page, or a pointer to Sources when no store of the needed kind is installed. */
export function StoreKindGate({ path, children }: { path: string; children: ReactNode }) {
  const isAvailable = usePageAvailability()
  const { navigate } = useRouter()
  const requirement = PAGE_STORE_KIND[path]
  if (!requirement || isAvailable(path)) return children
  return (
    <EmptyState
      icon={<Radio size={24} />}
      title="Nothing to show yet"
      description={`This page needs at least one ${requirement.noun}. Install a source pack that has one, or add it under Sources.`}
      action={
        <Button variant="primary" onClick={() => navigate('/sources')}>
          Go to Sources
        </Button>
      }
    />
  )
}
