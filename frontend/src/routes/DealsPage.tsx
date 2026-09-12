import { useState } from 'react'
import { Flame } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { PageHeader } from '@/components/Layout'
import { Badge, EmptyState, ErrorNote, Select, Skeleton } from '@/components/ui'
import { api } from '@/lib/api'
import { money } from '@/lib/format'

export function DealsPage() {
  const [hours, setHours] = useState('168')
  const deals = useQuery({ queryKey: ['deals', hours], queryFn: () => api.deals(Number(hours), 40) })
  return <>
    <PageHeader title="Deals" description="Products and listings priced materially below their own history or comparable market prices." actions={<Select value={hours} onChange={(event) => setHours(event.target.value)} aria-label="Deal time window"><option value="24">Last 24 hours</option><option value="168">Last 7 days</option><option value="720">Last 30 days</option></Select>} />
    {deals.error && <ErrorNote error={deals.error} />}
    {deals.isPending && <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">{Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="h-32" />)}</div>}
    {!deals.isPending && !deals.data?.length && <EmptyState icon={<Flame size={24} />} title="No strong deals yet" description="Deals appear after enough comparable prices or product history has accumulated." />}
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">{deals.data?.map((deal) => <a key={`${deal.kind}-${deal.listing_id ?? deal.offer_id}`} href={deal.url} target="_blank" rel="noreferrer" className="surface block p-4 transition-colors hover:border-[var(--border-strong)]"><div className="mb-2 flex items-center justify-between gap-2"><Badge tone="down">−{Math.round(deal.discount_pct)}%</Badge><strong className="tnum">{money(deal.price_eur)}</strong></div><p className="line-clamp-3 text-sm font-medium">{deal.title}</p><p className="mt-2 text-xs faint">{deal.kind === 'offer' ? 'Below its price history' : 'Below comparable listings'}{deal.source_name ? ` · ${deal.source_name}` : ''}</p></a>)}</div>
  </>
}
