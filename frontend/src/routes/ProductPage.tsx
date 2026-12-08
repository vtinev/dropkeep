import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ExternalLink, Link2Off, Plus } from 'lucide-react'
import { PageHeader } from '@/components/Layout'
import { WatchModal } from '@/components/WatchModal'
import { AddToListButton } from '@/components/AddToList'
import { ProductPriceChart } from '@/components/PriceChart'
import { Button, ErrorNote, Skeleton, Stat, useToast } from '@/components/ui'
import { api } from '@/lib/api'
import { downloadFile } from '@/lib/download'
import { ago, money, parseApiDate } from '@/lib/format'

export function ProductPage({ id }: { id: number }) {
  const [tracking, setTracking] = useState(false)
  const toast = useToast()
  const client = useQueryClient()
  const product = useQuery({
    queryKey: ['product', id],
    queryFn: () => api.product(id),
    enabled: Number.isFinite(id),
  })
  const history = useQuery({
    queryKey: ['product-history', id],
    queryFn: () => api.productHistory(id),
    enabled: Number.isFinite(id),
  })
  const sources = useQuery({ queryKey: ['sources'], queryFn: () => api.sources() })
  const exportCsv = useMutation({
    mutationFn: () => api.productHistoryCsv(id),
    onSuccess: (csv) => downloadFile(csv, `product-${id}-history.csv`, 'text/csv'),
    onError: (error) => toast(error.message, 'error'),
  })
  const watches = useQuery({ queryKey: ['watches'], queryFn: () => api.watches() })
  const existing = watches.data?.find((watch) => watch.type === 'product' && watch.product_id === id)
  const detach = useMutation({
    mutationFn: api.detachOffer,
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ['product', id] })
      toast('Offer moved to its own product')
    },
    onError: (error) => toast(error.message, 'error'),
  })

  if (!Number.isFinite(id)) return <ErrorNote error="Product not found" />
  if (product.isPending) return <Skeleton className="h-72 w-full" />
  if (product.error || !product.data) return <ErrorNote error={product.error ?? 'Product not found'} />
  const item = product.data
  return (
    <>
      <PageHeader
        title={item.title}
        description={[item.brand, item.model].filter(Boolean).join(', ') || 'Canonical product'}
        actions={
          <>
            <AddToListButton variant="button" target={{ kind: 'product', ref_id: id, title: item.title }} />
            <Button variant="primary" onClick={() => setTracking(true)}>
              <Plus size={15} /> {existing ? 'Edit tracking' : 'Track'}
            </Button>
          </>
        }
      />
      <div className="mb-6 grid gap-3 sm:grid-cols-3">
        <Stat label="Lowest listed + known shipping" value={money(item.best_price_eur)} />
        <Stat label="All-time low" value={money(item.lowest_ever_eur)} />
        <Stat label="All-time high" value={money(item.highest_ever_eur)} />
      </div>
      <section className="surface mb-4 p-3 sm:p-4">
        <div className="mb-4 flex items-center justify-between gap-3">
          <h2 className="font-semibold">Price history</h2>
          <Button size="sm" loading={exportCsv.isPending} onClick={() => exportCsv.mutate()}>
            Export CSV
          </Button>
        </div>
        {history.isPending ? (
          <Skeleton className="h-72" />
        ) : history.error ? (
          <ErrorNote error={history.error} />
        ) : (
          <ProductPriceChart history={history.data!} />
        )}
      </section>
      <section className="surface overflow-hidden">
        <h2 className="border-b border-[var(--border)] px-4 py-3 font-semibold">Offers</h2>
        {item.offers.map((offer) => {
          const source = sources.data?.find((source) => source.id === offer.source_id)
          const stale =
            !offer.is_active ||
            Date.now() - parseApiDate(offer.last_seen_at).getTime() >
              Math.max(24 * 60, (source?.schedule_minutes ?? 60) * 3) * 60_000
          return (
            <div
              key={offer.id}
              className="flex items-center gap-4 border-b border-[var(--border)] px-4 py-3 last:border-0 hover:bg-[var(--surface-hover)]"
            >
              <div className="min-w-0 flex-1">
                <a
                  href={offer.url}
                  target="_blank"
                  rel="noreferrer"
                  className="truncate text-sm font-medium hover:text-[var(--accent)]"
                >
                  {offer.title}
                </a>
                <p className="text-xs faint">
                  {[
                    source?.name,
                    !offer.is_active ? 'Inactive' : offer.in_stock ? 'In stock' : 'Out of stock',
                    offer.seller,
                    offer.shipping_eur == null
                      ? 'Shipping unknown'
                      : offer.shipping_eur === 0
                        ? 'Free shipping'
                        : `${money(offer.shipping_eur)} shipping`,
                  ]
                    .filter(Boolean)
                    .join(', ')}
                </p>
                <p
                  className={`mt-1 text-xs ${stale || source?.needs_attention ? 'text-[var(--bad)]' : 'faint'}`}
                >
                  Checked {ago(offer.last_seen_at)}
                  {stale ? ', stale price' : ''}
                  {source?.needs_attention ||
                  ['error', 'blocked', 'degraded'].includes(source?.last_status ?? '')
                    ? ', source needs attention'
                    : ''}
                </p>
              </div>
              <div className="text-right">
                <strong className="tnum">
                  {money(
                    offer.current_price_eur == null
                      ? null
                      : offer.current_price_eur + (offer.shipping_eur ?? 0),
                  )}
                </strong>
                {offer.shipping_eur != null && offer.current_price_eur != null ? (
                  <p className="text-[10px] faint">landed</p>
                ) : null}
              </div>
              <AddToListButton target={{ kind: 'offer', ref_id: offer.id, title: offer.title }} />
              <Button
                size="icon"
                variant="ghost"
                title="This offer is a different product"
                aria-label="Detach mismatched offer"
                onClick={() => detach.mutate(offer.id)}
              >
                <Link2Off size={14} />
              </Button>
              <a href={offer.url} target="_blank" rel="noreferrer" aria-label="Open offer">
                <ExternalLink size={14} className="faint" />
              </a>
            </div>
          )
        })}
      </section>
      <WatchModal
        open={tracking}
        watch={existing}
        initial={{ type: 'product', product_id: id, product_title: item.title }}
        onClose={() => setTracking(false)}
      />
    </>
  )
}
