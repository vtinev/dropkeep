import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bell, BellOff, BellPlus, FlaskConical, Pencil, Play, Plus, Trash2 } from 'lucide-react'
import { PageHeader } from '@/components/Layout'
import { PromoWatchModal, scheduleLabel } from '@/components/PromoWatchModal'
import { Badge, Button, Checkbox, EmptyState, ErrorNote, Input, Modal, Select, Toggle, useToast } from '@/components/ui'
import { api } from '@/lib/api'
import type { PromoSchedule, Watch, WatchTestResult } from '@/lib/api'
import { ago, money } from '@/lib/format'

export function WatchesPage() {
  const [creating, setCreating] = useState(() => new URLSearchParams(location.search).get('new') === '1')
  const [editing, setEditing] = useState<Watch | null>(null)
  const [testing, setTesting] = useState<Watch | null>(null)
  const [promoAlert, setPromoAlert] = useState<{ watch?: Watch } | null>(null)
  const client = useQueryClient()
  const toast = useToast()
  const watches = useQuery({ queryKey: ['watches'], queryFn: () => api.watches() })
  const refresh = () => client.invalidateQueries({ queryKey: ['watches'] })
  const update = useMutation({
    mutationFn: ({ id, body }: { id: number; body: Record<string, unknown> }) => api.updateWatch(id, body),
    onSuccess: () => { refresh(); toast('Watch updated') },
    onError: (error) => toast(error.message, 'error'),
  })
  const remove = useMutation({ mutationFn: api.deleteWatch, onSuccess: () => { refresh(); toast('Watch deleted') }, onError: (error) => toast(error.message, 'error') })
  const run = useMutation({
    mutationFn: api.runWatch,
    onSuccess: (result) => {
      refresh()
      if (result.sent === undefined) toast('Watch run started')
      else if (result.sent) toast(`Sent ${result.matches} matching offer${result.matches === 1 ? '' : 's'} to Telegram`)
      else if (!result.matches) toast('No current offers match this alert')
      else toast('Could not send to Telegram — check pairing in Settings', 'error')
    },
    onError: (error) => toast(error.message, 'error'),
  })
  const mute = useMutation({ mutationFn: ({ id, hours }: { id: number; hours: number }) => api.muteWatch(id, hours), onSuccess: () => { refresh(); toast('Mute updated') }, onError: (error) => toast(error.message, 'error') })

  return (
    <>
      <PageHeader title="Watches" description="Price drops, restocks, and newly matching listings." actions={<><Button onClick={() => setPromoAlert({})}><BellPlus size={15} /> Promotion alert</Button><Button variant="primary" onClick={() => setCreating(true)}><Plus size={15} /> New watch</Button></>} />
      {watches.isPending && <div className="surface h-40 animate-pulse" />}
      {watches.error && <ErrorNote error={watches.error} />}
      {watches.data?.length ? (
        <div className="space-y-3">
          {watches.data.map((watch) => (
            <WatchRow
              key={watch.id}
              watch={watch}
              busy={run.isPending && run.variables === watch.id}
              onToggle={(enabled) => update.mutate({ id: watch.id, body: { enabled } })}
              onEdit={() => (watch.type === 'promotion' ? setPromoAlert({ watch }) : setEditing(watch))}
              onTest={() => setTesting(watch)}
              onRun={() => run.mutate(watch.id)}
              onMute={() => mute.mutate({ id: watch.id, hours: watch.muted_until ? 0 : 24 })}
              onDelete={() => { if (confirm(`Delete “${watch.name}”?`)) remove.mutate(watch.id) }}
            />
          ))}
        </div>
      ) : !watches.isPending && (
        <EmptyState icon={<Bell size={24} />} title="Nothing tracked yet" description="Create a search watch here, or track a product from search results." action={<Button onClick={() => setCreating(true)}>Create your first watch</Button>} />
      )}
      <CreateWatch open={creating} onClose={() => setCreating(false)} onCreated={() => { setCreating(false); refresh(); toast('Watch created') }} />
      {editing && <EditWatchModal key={editing.id} watch={editing} onClose={() => setEditing(null)} onSave={(body) => update.mutate({ id: editing.id, body }, { onSuccess: () => setEditing(null) })} saving={update.isPending} />}
      {testing && <TestWatchModal watch={testing} onClose={() => setTesting(null)} />}
      <PromoWatchModal open={!!promoAlert} watch={promoAlert?.watch} onClose={() => setPromoAlert(null)} />
    </>
  )
}

function WatchRow({ watch, busy, onToggle, onEdit, onTest, onRun, onMute, onDelete }: { watch: Watch; busy: boolean; onToggle: (enabled: boolean) => void; onEdit: () => void; onTest: () => void; onRun: () => void; onMute: () => void; onDelete: () => void }) {
  const bounds = [watch.criteria.min_price_eur != null && `from ${money(Number(watch.criteria.min_price_eur))}`, watch.criteria.max_price_eur != null && `up to ${money(Number(watch.criteria.max_price_eur))}`].filter(Boolean).join(' · ')
  const muted = Boolean(watch.muted_until && new Date(watch.muted_until) > new Date())
  return (
    <article className="surface p-4">
      <div className="flex flex-wrap items-start gap-4">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2"><h2 className="truncate font-medium">{watch.name}</h2><Badge tone={watch.type === 'product' ? 'accent' : 'neutral'}>{watch.type.replace('_', ' ')}</Badge>{muted && <Badge tone="warn">Muted until {new Date(watch.muted_until!).toLocaleString()}</Badge>}</div>
          <p className="mt-1 text-sm muted">{watch.type === 'promotion' ? promoSummary(watch) : <>{watch.query || (watch.target_price_eur ? `Target ${money(watch.target_price_eur)}` : `${watch.drop_threshold_pct}% drop`)}{bounds && ` · ${bounds}`}</>}</p>
          <p className="mt-1 text-xs faint">{watch.type === 'promotion' ? `${scheduleLabel(watch.criteria.schedule as PromoSchedule | undefined, watch.check_interval_minutes)} via Telegram` : `Every ${watch.check_interval_minutes < 60 ? `${watch.check_interval_minutes} min` : `${watch.check_interval_minutes / 60} h`}`}{watch.last_checked_at ? ` · checked ${ago(watch.last_checked_at)}` : ' · not checked yet'}{watch.last_triggered_at ? ` · triggered ${ago(watch.last_triggered_at)}` : ''}</p>
        </div>
        <Toggle checked={watch.enabled} onChange={onToggle} label={`Enable ${watch.name}`} />
      </div>
      <div className="mt-3 flex flex-wrap gap-2 border-t border-[var(--border)] pt-3">
        <Button size="sm" variant="ghost" onClick={onEdit}><Pencil size={13} /> Edit</Button>
        <Button size="sm" variant="ghost" onClick={onTest}><FlaskConical size={13} /> Test</Button>
        <Button size="sm" variant="ghost" loading={busy} disabled={!watch.enabled} onClick={onRun}><Play size={13} /> Run now</Button>
        <Button size="sm" variant="ghost" onClick={onMute}><BellOff size={13} /> {muted ? 'Unmute' : 'Mute 24h'}</Button>
        <Button size="sm" variant="danger" className="ml-auto" onClick={onDelete}><Trash2 size={13} /> Delete</Button>
      </div>
    </article>
  )
}

function promoSummary(watch: Watch): string {
  const c = watch.criteria as { keywords?: string[]; exclude?: string[]; skip_suspicious?: boolean; chains?: string[]; categories?: string[]; min_discount?: number | null; max_price_eur?: number | null }
  const bits = [
    c.keywords?.length ? c.keywords.join(', ') : 'Any product',
    c.exclude?.length ? `not ${c.exclude.join(', ')}` : null,
    c.chains?.length ? `${c.chains.length} store${c.chains.length === 1 ? '' : 's'}` : 'all stores',
    c.categories?.length ? c.categories.join(', ') : null,
    c.min_discount ? `≥ ${c.min_discount}% off` : null,
    c.max_price_eur != null ? `≤ ${money(c.max_price_eur)}` : null,
    c.skip_suspicious ? 'real discounts only' : null,
  ]
  return bits.filter(Boolean).join(' · ')
}

function EditWatchModal({ watch, onClose, onSave, saving }: { watch: Watch; onClose: () => void; onSave: (body: Record<string, unknown>) => void; saving: boolean }) {
  const [name, setName] = useState(watch.name)
  const [query, setQuery] = useState(watch.query ?? '')
  const [minPrice, setMinPrice] = useState(String(watch.criteria.min_price_eur ?? ''))
  const [maxPrice, setMaxPrice] = useState(String(watch.criteria.max_price_eur ?? ''))
  const [exclude, setExclude] = useState(((watch.criteria.exclude_words as string[] | undefined) ?? []).join(', '))
  const [excludeSellers, setExcludeSellers] = useState(((watch.criteria.exclude_sellers as string[] | undefined) ?? []).join(', '))
  const [target, setTarget] = useState(String(watch.target_price_eur ?? ''))
  const [notifyOn, setNotifyOn] = useState(watch.notify_on)
  const [threshold, setThreshold] = useState(String(watch.drop_threshold_pct))
  const [interval, setInterval] = useState(String(watch.check_interval_minutes))
  const [instant, setInstant] = useState(watch.notify_instant)
  const [digest, setDigest] = useState(watch.include_in_digest)
  const criteria = { ...watch.criteria, ...(minPrice ? { min_price_eur: Number(minPrice) } : { min_price_eur: undefined }), ...(maxPrice ? { max_price_eur: Number(maxPrice) } : { max_price_eur: undefined }), exclude_words: exclude.split(',').map((word) => word.trim()).filter(Boolean), exclude_sellers: excludeSellers.split(',').map((seller) => seller.trim()).filter(Boolean) }
  return <Modal open onClose={onClose} title={`Edit ${watch.name}`}>
    <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); onSave({ name, query: watch.type === 'product' ? undefined : query, criteria, target_price_eur: target ? Number(target) : null, notify_on: notifyOn, drop_threshold_pct: Number(threshold), check_interval_minutes: Number(interval), notify_instant: instant, include_in_digest: digest }) }}>
      <label className="block space-y-1.5"><span className="text-sm font-medium">Name</span><Input value={name} onChange={(event) => setName(event.target.value)} required /></label>
      {watch.type !== 'product' && <label className="block space-y-1.5"><span className="text-sm font-medium">Query</span><Input value={query} onChange={(event) => setQuery(event.target.value)} required /></label>}
      {watch.type === 'product' ? <div className="grid grid-cols-2 gap-3"><label className="space-y-1.5"><span className="text-sm font-medium">Notify when</span><Select value={notifyOn} onChange={(event) => setNotifyOn(event.target.value)}><option value="any_drop">Price drops</option><option value="below_target">Below target</option><option value="restock">Back in stock</option></Select></label><label className="space-y-1.5"><span className="text-sm font-medium">Target (€)</span><Input type="number" min="0" value={target} onChange={(event) => setTarget(event.target.value)} /></label></div> : <div className="grid grid-cols-2 gap-3"><label className="space-y-1.5"><span className="text-sm font-medium">Min price (€)</span><Input type="number" min="0" value={minPrice} onChange={(event) => setMinPrice(event.target.value)} /></label><label className="space-y-1.5"><span className="text-sm font-medium">Max price (€)</span><Input type="number" min="0" value={maxPrice} onChange={(event) => setMaxPrice(event.target.value)} /></label></div>}
      <label className="block space-y-1.5"><span className="text-sm font-medium">Exclude words <span className="faint">(comma separated)</span></span><Input value={exclude} onChange={(event) => setExclude(event.target.value)} placeholder="broken, parts only, case" /></label>
      {watch.type !== 'product' && <label className="block space-y-1.5"><span className="text-sm font-medium">Exclude sellers <span className="faint">(comma separated)</span></span><Input value={excludeSellers} onChange={(event) => setExcludeSellers(event.target.value)} placeholder="seller name" /></label>}
      <div className="grid grid-cols-2 gap-3"><label className="space-y-1.5"><span className="text-sm font-medium">Drop threshold (%)</span><Input type="number" min="0" max="100" value={threshold} onChange={(event) => setThreshold(event.target.value)} /></label><label className="space-y-1.5"><span className="text-sm font-medium">Check every</span><Select value={interval} onChange={(event) => setInterval(event.target.value)}><option value="30">30 minutes</option><option value="60">Hour</option><option value="240">4 hours</option><option value="360">6 hours</option><option value="1440">Day</option></Select></label></div>
      <div className="flex flex-wrap gap-4"><Checkbox checked={instant} onChange={setInstant} label="Instant alerts" /><Checkbox checked={digest} onChange={setDigest} label="Include in digest" /></div>
      <div className="flex justify-end gap-2"><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button><Button type="submit" variant="primary" loading={saving}>Save changes</Button></div>
    </form>
  </Modal>
}

function TestWatchModal({ watch, onClose }: { watch: Watch; onClose: () => void }) {
  const test = useQuery({ queryKey: ['watch-test', watch.id], queryFn: () => api.testWatch(watch.id) })
  return <Modal open onClose={onClose} title={`Matches for ${watch.name}`} wide>
    {test.isPending && <p className="text-sm muted">Checking stored {watch.type === 'promotion' ? 'promotions' : 'listings'}…</p>}
    {test.error && <ErrorNote error={test.error} />}
    {test.data && !test.data.length && <EmptyState title="No current matches" description="The watch is valid; no stored listing currently satisfies every criterion." />}
    <div className="space-y-2">{test.data?.map((result: WatchTestResult) => <a key={`${result.kind}:${result.id}`} href={result.url} target="_blank" rel="noreferrer" className="flex items-center justify-between gap-3 rounded-lg border border-[var(--border)] p-3 hover:bg-[var(--surface-hover)]"><span className="min-w-0"><span className="line-clamp-2 text-sm">{result.title}</span><span className="text-xs faint">{result.source_name}{result.seller ? ` · ${result.seller}` : ''} · {result.kind}</span></span><strong className="shrink-0 text-sm">{money(result.price_eur)}</strong></a>)}</div>
  </Modal>
}

function CreateWatch({ open, onClose, onCreated }: { open: boolean; onClose: () => void; onCreated: () => void }) {
  const [name, setName] = useState('')
  const [query, setQuery] = useState('')
  const [maxPrice, setMaxPrice] = useState('')
  const [minPrice, setMinPrice] = useState('')
  const [exclude, setExclude] = useState('')
  const [excludeSellers, setExcludeSellers] = useState('')
  const [interval, setInterval] = useState('60')
  useEffect(() => { if (!open) { setName(''); setQuery(''); setMaxPrice(''); setMinPrice(''); setExclude(''); setExcludeSellers('') } }, [open])
  const create = useMutation({ mutationFn: () => api.createWatch({ type: 'search', name: name || undefined, query, criteria: { ...(minPrice ? { min_price_eur: Number(minPrice) } : {}), ...(maxPrice ? { max_price_eur: Number(maxPrice) } : {}), exclude_words: exclude.split(',').map((word) => word.trim()).filter(Boolean), exclude_sellers: excludeSellers.split(',').map((seller) => seller.trim()).filter(Boolean) }, check_interval_minutes: Number(interval) }), onSuccess: onCreated })
  return <Modal open={open} onClose={onClose} title="New search watch">
    <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); create.mutate() }}>
      <label className="block space-y-1.5"><span className="text-sm font-medium">Search query</span><Input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="ThinkPad T14 Gen 4" autoFocus required /></label>
      <label className="block space-y-1.5"><span className="text-sm font-medium">Name <span className="faint">(optional)</span></span><Input value={name} onChange={(event) => setName(event.target.value)} /></label>
      <div className="grid grid-cols-2 gap-3"><label className="space-y-1.5"><span className="text-sm font-medium">Min price (€)</span><Input type="number" min="0" value={minPrice} onChange={(event) => setMinPrice(event.target.value)} /></label><label className="space-y-1.5"><span className="text-sm font-medium">Max price (€)</span><Input type="number" min="0" value={maxPrice} onChange={(event) => setMaxPrice(event.target.value)} /></label></div>
      <label className="block space-y-1.5"><span className="text-sm font-medium">Exclude words</span><Input value={exclude} onChange={(event) => setExclude(event.target.value)} placeholder="broken, parts only" /></label>
      <label className="block space-y-1.5"><span className="text-sm font-medium">Exclude sellers</span><Input value={excludeSellers} onChange={(event) => setExcludeSellers(event.target.value)} placeholder="seller name" /></label>
      <label className="block space-y-1.5"><span className="text-sm font-medium">Check every</span><Select value={interval} onChange={(event) => setInterval(event.target.value)}><option value="30">30 minutes</option><option value="60">Hour</option><option value="360">6 hours</option><option value="1440">Day</option></Select></label>
      {create.error && <p className="text-sm text-[var(--color-up)]">{create.error.message}</p>}
      <div className="flex justify-end gap-2"><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button><Button type="submit" variant="primary" loading={create.isPending} disabled={!query.trim()}>Create watch</Button></div>
    </form>
  </Modal>
}
