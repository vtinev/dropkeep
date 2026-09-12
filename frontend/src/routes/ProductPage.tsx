import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ExternalLink, Link2Off, Plus } from 'lucide-react'
import { PageHeader } from '@/components/Layout'
import { ProductPriceChart } from '@/components/PriceChart'
import { Button, Checkbox, ErrorNote, Input, Modal, Select, Skeleton, Stat, useToast } from '@/components/ui'
import { api } from '@/lib/api'
import { money } from '@/lib/format'

export function ProductPage({ id }: { id: number }) {
  const [tracking, setTracking] = useState(false)
  const toast = useToast()
  const client = useQueryClient()
  const product = useQuery({ queryKey: ['product', id], queryFn: () => api.product(id), enabled: Number.isFinite(id) })
  const history = useQuery({ queryKey: ['product-history', id], queryFn: () => api.productHistory(id), enabled: Number.isFinite(id) })
  const watches = useQuery({ queryKey: ['watches'], queryFn: () => api.watches() })
  const existing = watches.data?.find((watch) => watch.type === 'product' && watch.product_id === id)
  const detach = useMutation({ mutationFn: api.detachOffer, onSuccess: () => { client.invalidateQueries({ queryKey: ['product', id] }); toast('Offer moved to its own product') }, onError: (error) => toast(error.message, 'error') })

  if (product.isPending) return <Skeleton className="h-72 w-full" />
  if (product.error || !product.data) return <ErrorNote error={product.error ?? 'Product not found'} />
  const item = product.data
  return (
    <>
      <PageHeader
        title={item.title}
        description={[item.brand, item.model].filter(Boolean).join(' · ') || 'Canonical product'}
        actions={<Button variant="primary" onClick={() => setTracking(true)}><Plus size={15} /> {existing ? 'Edit tracking' : 'Track'}</Button>}
      />
      <div className="mb-6 grid gap-3 sm:grid-cols-3">
        <Stat label="Best now" value={money(item.best_price_eur)} />
        <Stat label="All-time low" value={money(item.lowest_ever_eur)} />
        <Stat label="All-time high" value={money(item.highest_ever_eur)} />
      </div>
      <section className="surface mb-6 p-4 sm:p-5">
        <h2 className="mb-4 font-semibold">Price history</h2>
        {history.isPending ? <Skeleton className="h-72" /> : history.error ? <ErrorNote error={history.error} /> : <ProductPriceChart history={history.data!} />}
      </section>
      <section className="surface overflow-hidden">
        <h2 className="border-b border-[var(--border)] px-4 py-3 font-semibold">Offers</h2>
        {item.offers.map((offer) => (
          <div key={offer.id} className="flex items-center gap-4 border-b border-[var(--border)] px-4 py-3 last:border-0 hover:bg-[var(--surface-hover)]">
            <div className="min-w-0 flex-1"><a href={offer.url} target="_blank" rel="noreferrer" className="truncate text-sm font-medium hover:text-[var(--accent)]">{offer.title}</a><p className="text-xs faint">{offer.in_stock ? 'In stock' : 'Out of stock'}{offer.seller ? ` · ${offer.seller}` : ''}{offer.shipping_eur ? ` · ${money(offer.shipping_eur)} shipping` : ''}</p></div>
            <div className="text-right"><strong className="tnum">{money((offer.current_price_eur ?? 0) + (offer.shipping_eur ?? 0))}</strong>{offer.shipping_eur ? <p className="text-[10px] faint">landed</p> : null}</div>
            <Button size="icon" variant="ghost" title="This offer is a different product" aria-label="Detach mismatched offer" onClick={() => detach.mutate(offer.id)}><Link2Off size={14} /></Button><a href={offer.url} target="_blank" rel="noreferrer" aria-label="Open offer"><ExternalLink size={14} className="faint" /></a>
          </div>
        ))}
      </section>
      <ProductWatchModal open={tracking} productId={id} existing={existing} onClose={() => setTracking(false)} onSaved={() => { setTracking(false); client.invalidateQueries({ queryKey: ['watches'] }); toast(existing ? 'Tracking updated' : 'Product watch created') }} />
    </>
  )
}

function ProductWatchModal({ open, productId, existing, onClose, onSaved }: { open: boolean; productId: number; existing: import('@/lib/api').Watch | undefined; onClose: () => void; onSaved: () => void }) {
  const [notifyOn, setNotifyOn] = useState(existing?.notify_on ?? 'any_drop')
  const [target, setTarget] = useState(String(existing?.target_price_eur ?? ''))
  const [threshold, setThreshold] = useState(String(existing?.drop_threshold_pct ?? 5))
  const [interval, setInterval] = useState(String(existing?.check_interval_minutes ?? 240))
  const [sourceIds, setSourceIds] = useState<number[]>(existing?.source_ids ?? [])
  const sources = useQuery({ queryKey: ['sources'], queryFn: () => api.sources({ enabled: true }) })
  useEffect(() => {
    if (!open) return
    setNotifyOn(existing?.notify_on ?? 'any_drop')
    setTarget(String(existing?.target_price_eur ?? ''))
    setThreshold(String(existing?.drop_threshold_pct ?? 5))
    setInterval(String(existing?.check_interval_minutes ?? 240))
    setSourceIds(existing?.source_ids ?? [])
  }, [open, existing])
  const save = useMutation({
    mutationFn: () => existing
      ? api.updateWatch(existing.id, { notify_on: notifyOn, target_price_eur: target ? Number(target) : null, drop_threshold_pct: Number(threshold), check_interval_minutes: Number(interval), source_ids: sourceIds, enabled: true })
      : api.createWatch({ type: 'product', product_id: productId, notify_on: notifyOn, target_price_eur: target ? Number(target) : null, drop_threshold_pct: Number(threshold), check_interval_minutes: Number(interval), source_ids: sourceIds }),
    onSuccess: onSaved,
  })
  return <Modal open={open} onClose={onClose} title={existing ? 'Edit product tracking' : 'Track product'}>
    <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); save.mutate() }}>
      <label className="block space-y-1.5"><span className="text-sm font-medium">Notify when</span><Select value={notifyOn} onChange={(event) => setNotifyOn(event.target.value)}><option value="any_drop">Price drops by threshold</option><option value="below_target">Price reaches target</option><option value="restock">Any offer is back in stock</option></Select></label>
      <div className="grid grid-cols-2 gap-3"><label className="space-y-1.5"><span className="text-sm font-medium">Target price (€)</span><Input type="number" min="0" value={target} onChange={(event) => setTarget(event.target.value)} required={notifyOn === 'below_target'} /></label><label className="space-y-1.5"><span className="text-sm font-medium">Minimum drop (%)</span><Input type="number" min="0" max="100" value={threshold} onChange={(event) => setThreshold(event.target.value)} /></label></div>
      <label className="block space-y-1.5"><span className="text-sm font-medium">Refresh every</span><Select value={interval} onChange={(event) => setInterval(event.target.value)}><option value="60">Hour</option><option value="240">4 hours</option><option value="360">6 hours</option><option value="720">12 hours</option><option value="1440">Day</option></Select></label>
      <fieldset className="space-y-2"><legend className="text-sm font-medium">Sources <span className="faint">(none selected means all)</span></legend><div className="grid max-h-36 grid-cols-2 gap-2 overflow-auto rounded-lg border border-[var(--border)] p-3">{sources.isPending && <span className="text-xs faint">Loading sources…</span>}{sources.data?.filter((source) => source.kind !== 'real_estate').map((source) => <Checkbox key={source.id} checked={sourceIds.includes(source.id)} onChange={(checked) => setSourceIds((current) => checked ? [...current, source.id] : current.filter((id) => id !== source.id))} label={source.name} />)}</div></fieldset>
      {save.error && <p className="text-sm text-[var(--color-up)]">{save.error.message}</p>}
      <div className="flex justify-end gap-2"><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button><Button type="submit" variant="primary" loading={save.isPending}>Save tracking</Button></div>
    </form>
  </Modal>
}
