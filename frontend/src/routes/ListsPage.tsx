import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Check,
  ClipboardCopy,
  ExternalLink,
  ImageOff,
  ListPlus,
  Minus,
  Pencil,
  Plus,
  RotateCcw,
  Share2,
  ShoppingCart,
  Trash2,
  X,
} from 'lucide-react'
import { PageHeader } from '@/components/Layout'
import { Badge, Button, EmptyState, ErrorNote, Input, Skeleton, useToast } from '@/components/ui'
import { api } from '@/lib/api'
import type { ShoppingListDetail, ShoppingListItem, ShoppingListSummary } from '@/lib/api'
import { cn, daysUntil, localDate, money, NO_STORE, regionalLocale } from '@/lib/format'
import { useDebounced } from '@/lib/hooks'
import { renderListImage, shareListImage } from '@/lib/listImage'
import { useRouter } from '@/lib/router'

function endsLabel(iso: string | null): string | null {
  if (!iso) return null
  const days = daysUntil(iso)
  if (days < 0) return null
  if (days === 0) return 'Ends today'
  if (days === 1) return 'Ends tomorrow'
  return `Until ${localDate(iso).toLocaleDateString(regionalLocale(), { day: '2-digit', month: '2-digit' })}`
}

export function ListsPage() {
  const { query, navigate } = useRouter()
  const client = useQueryClient()
  const toast = useToast()
  const lists = useQuery({ queryKey: ['shopping-lists'], queryFn: api.shoppingLists })
  const requested = Number(query.get('list'))
  const selectedId = lists.data?.some((l) => l.id === requested) ? requested : lists.data?.[0]?.id
  const [newName, setNewName] = useState('')

  const select = (id: number) => navigate(`/lists?list=${id}`, { replace: true })

  const create = useMutation({
    mutationFn: (name: string) => api.createShoppingList(name),
    onSuccess: (created) => {
      setNewName('')
      void client.invalidateQueries({ queryKey: ['shopping-lists'] })
      select(created.id)
    },
    onError: (error) => toast(error.message, 'error'),
  })

  return (
    <>
      <PageHeader
        title="Shopping lists"
        description="Collect promotions, offers and products from any page with the cart button, then tick them off in the store."
      />
      {lists.error && <ErrorNote error={lists.error} />}
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
        <aside className="space-y-3">
          {lists.isPending ? (
            <Skeleton className="h-40" />
          ) : (
            <nav
              aria-label="Shopping lists"
              className="flex gap-2 overflow-x-auto pb-1 lg:flex-col lg:overflow-visible lg:pb-0"
            >
              {lists.data?.map((list) => (
                <ListTab
                  key={list.id}
                  list={list}
                  active={list.id === selectedId}
                  onSelect={() => select(list.id)}
                />
              ))}
            </nav>
          )}
          <form
            className="flex gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              if (newName.trim()) create.mutate(newName.trim())
            }}
          >
            <Input
              value={newName}
              onChange={(event) => setNewName(event.target.value)}
              placeholder="New list name"
              aria-label="New list name"
              maxLength={120}
            />
            <Button
              type="submit"
              variant="primary"
              disabled={!newName.trim()}
              loading={create.isPending}
              aria-label="Create list"
            >
              {!create.isPending && <ListPlus size={15} />}
            </Button>
          </form>
        </aside>
        <section className="min-w-0">
          {!lists.isPending && !lists.data?.length && (
            <div className="surface">
              <EmptyState
                icon={<ShoppingCart size={26} />}
                title="No shopping lists yet"
                description="Create one here, or press the cart button on any promotion, search result or product."
              />
            </div>
          )}
          {selectedId != null && (
            <ListView
              key={selectedId}
              listId={selectedId}
              onDeleted={() => navigate('/lists', { replace: true })}
            />
          )}
        </section>
      </div>
    </>
  )
}

function ListTab({
  list,
  active,
  onSelect,
}: {
  list: ShoppingListSummary
  active: boolean
  onSelect: () => void
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-current={active ? 'page' : undefined}
      className={cn(
        'flex min-w-40 shrink-0 items-center gap-2 rounded-[var(--radius-control)] border px-3 py-2 text-left text-sm transition-colors lg:min-w-0',
        active
          ? 'border-[var(--accent)] bg-[var(--surface)] font-medium shadow-[var(--shadow-card)]'
          : 'border-[var(--border)] bg-[var(--bg-subtle)] hover:bg-[var(--surface-hover)]',
      )}
    >
      <ShoppingCart size={14} className={active ? 'text-[var(--accent)]' : 'faint'} />
      <span className="min-w-0 flex-1 truncate">{list.name}</span>
      <span className="shrink-0 text-xs faint tnum">{list.open_count}</span>
    </button>
  )
}

function ListView({ listId, onDeleted }: { listId: number; onDeleted: () => void }) {
  const client = useQueryClient()
  const toast = useToast()
  const detail = useQuery({ queryKey: ['shopping-list', listId], queryFn: () => api.shoppingList(listId) })
  const [renaming, setRenaming] = useState(false)
  const [name, setName] = useState('')
  const [custom, setCustom] = useState('')

  const sync = (data?: ShoppingListDetail) => {
    if (data) client.setQueryData(['shopping-list', listId], data)
    else void client.invalidateQueries({ queryKey: ['shopping-list', listId] })
    void client.invalidateQueries({ queryKey: ['shopping-lists'] })
    void client.invalidateQueries({ queryKey: ['shopping-index'] })
  }
  const onError = (error: Error) => toast(error.message, 'error')

  // Item edits update the cached list in place first so ticking items off in a
  // store does not wait for the round trip.
  const patchLocal = (itemId: number, change: Partial<ShoppingListItem>) =>
    client.setQueryData<ShoppingListDetail>(
      ['shopping-list', listId],
      (old) => old && { ...old, items: old.items.map((i) => (i.id === itemId ? { ...i, ...change } : i)) },
    )

  const update = useMutation({
    mutationFn: ({ itemId, change }: { itemId: number; change: Partial<ShoppingListItem> }) =>
      api.updateShoppingItem(listId, itemId, change),
    onMutate: ({ itemId, change }) => patchLocal(itemId, change),
    onSettled: () => sync(),
    onError,
  })
  const remove = useMutation({
    mutationFn: (itemId: number) => api.deleteShoppingItem(listId, itemId),
    onMutate: (itemId) =>
      client.setQueryData<ShoppingListDetail>(
        ['shopping-list', listId],
        (old) => old && { ...old, items: old.items.filter((i) => i.id !== itemId) },
      ),
    onSettled: () => sync(),
    onError,
  })
  const addCustom = useMutation({
    mutationFn: (title: string) => api.addShoppingItem(listId, { kind: 'custom', title }),
    onSuccess: () => {
      setCustom('')
      sync()
    },
    onError,
  })
  const rename = useMutation({
    mutationFn: (value: string) => api.updateShoppingList(listId, { name: value }),
    onSuccess: (data) => {
      setRenaming(false)
      sync(data)
    },
    onError,
  })
  const clearChecked = useMutation({
    mutationFn: () => api.clearCheckedItems(listId),
    onSuccess: sync,
    onError,
  })
  const uncheckAll = useMutation({ mutationFn: () => api.uncheckAllItems(listId), onSuccess: sync, onError })
  const deleteList = useMutation({
    mutationFn: () => api.deleteShoppingList(listId),
    onSuccess: () => {
      client.removeQueries({ queryKey: ['shopping-list', listId] })
      void client.invalidateQueries({ queryKey: ['shopping-lists'] })
      void client.invalidateQueries({ queryKey: ['shopping-index'] })
      toast('List deleted')
      onDeleted()
    },
    onError,
  })
  const copy = useMutation({
    mutationFn: async () => {
      const { text } = await api.shoppingListText(listId)
      await navigator.clipboard.writeText(text)
    },
    onSuccess: () => toast('List copied as text'),
    onError: () => toast('Could not copy to the clipboard', 'error'),
  })

  const data = detail.data
  useEffect(() => {
    if (data && !renaming) setName(data.name)
  }, [data, renaming])

  // The picture is drawn ahead of the tap: phones only open the share sheet
  // within a few seconds of one, and loading product photos can take longer.
  const [picture, setPicture] = useState<{ data: ShoppingListDetail; blob: Blob } | null>(null)
  const settled = useDebounced(data)
  useEffect(() => {
    if (!settled?.items.length) return
    let stale = false
    renderListImage(settled).then(
      (blob) => {
        if (!stale) setPicture({ data: settled, blob })
      },
      () => {},
    )
    return () => {
      stale = true
    }
  }, [settled])
  const share = useMutation({
    mutationFn: async () => {
      if (!data) throw new Error('List not loaded')
      const blob = picture?.data === data ? picture.blob : await renderListImage(data)
      return shareListImage(blob, data.name)
    },
    onSuccess: (outcome) => {
      if (outcome === 'downloaded') toast('List saved as a picture')
    },
    onError: () => toast('Could not make the picture', 'error'),
  })

  const groups = useMemo(() => {
    const map = new Map<string, ShoppingListItem[]>()
    for (const item of data?.items ?? []) {
      const key = item.store || NO_STORE
      map.set(key, [...(map.get(key) ?? []), item])
    }
    return [...map.entries()]
      .map(([store, items]) => ({
        store,
        // Ticked items sink to the bottom of their store.
        items: [...items].sort((a, b) => Number(a.checked) - Number(b.checked) || a.position - b.position),
        subtotal: items
          .filter((i) => !i.checked && i.price_eur != null)
          .reduce((sum, i) => sum + i.price_eur! * i.quantity, 0),
        open: items.filter((i) => !i.checked).length,
      }))
      .sort(
        (a, b) =>
          Number(a.open === 0) - Number(b.open === 0) ||
          Number(a.store === NO_STORE) - Number(b.store === NO_STORE) ||
          a.store.localeCompare(b.store),
      )
  }, [data?.items])

  if (detail.isPending) return <Skeleton className="h-72" />
  if (detail.error || !data) return <ErrorNote error={detail.error ?? 'List not found'} />
  const checkedCount = data.item_count - data.open_count

  return (
    <div className="surface overflow-hidden">
      <header className="flex flex-wrap items-center gap-2 border-b border-[var(--border)] px-4 py-3">
        {renaming ? (
          <form
            className="flex min-w-0 flex-1 basis-full gap-2 sm:basis-0"
            onSubmit={(event) => {
              event.preventDefault()
              if (name.trim()) rename.mutate(name.trim())
            }}
          >
            <Input
              value={name}
              onChange={(event) => setName(event.target.value)}
              aria-label="List name"
              maxLength={120}
              autoFocus
            />
            <Button
              type="submit"
              size="icon"
              variant="primary"
              loading={rename.isPending}
              aria-label="Save name"
            >
              {!rename.isPending && <Check size={15} />}
            </Button>
            <Button
              type="button"
              size="icon"
              variant="ghost"
              onClick={() => setRenaming(false)}
              aria-label="Cancel rename"
            >
              <X size={15} />
            </Button>
          </form>
        ) : (
          <div className="flex min-w-0 flex-1 basis-full items-center gap-1.5 sm:basis-0">
            <h2 className="truncate text-lg font-semibold">{data.name}</h2>
            <Button
              size="icon"
              variant="ghost"
              onClick={() => setRenaming(true)}
              aria-label="Rename list"
              className="h-8 w-8"
            >
              <Pencil size={14} />
            </Button>
          </div>
        )}
        <div className="flex flex-wrap gap-1.5">
          <Button
            size="sm"
            variant="primary"
            onClick={() => share.mutate()}
            loading={share.isPending}
            disabled={!data.item_count}
          >
            <Share2 size={14} /> Share as picture
          </Button>
          <Button
            size="sm"
            onClick={() => copy.mutate()}
            loading={copy.isPending}
            disabled={!data.item_count}
          >
            <ClipboardCopy size={14} /> Copy
          </Button>
          {checkedCount > 0 && (
            <Button size="sm" onClick={() => uncheckAll.mutate()} loading={uncheckAll.isPending}>
              <RotateCcw size={14} /> Untick all
            </Button>
          )}
          {checkedCount > 0 && (
            <Button size="sm" onClick={() => clearChecked.mutate()} loading={clearChecked.isPending}>
              <Check size={14} /> Remove ticked ({checkedCount})
            </Button>
          )}
          <Button
            size="sm"
            variant="danger"
            loading={deleteList.isPending}
            onClick={() => {
              if (window.confirm(`Delete the list "${data.name}" and its ${data.item_count} items?`))
                deleteList.mutate()
            }}
          >
            <Trash2 size={14} /> Delete list
          </Button>
        </div>
      </header>

      <form
        className="flex gap-2 border-b border-[var(--border)] px-4 py-3"
        onSubmit={(event) => {
          event.preventDefault()
          if (custom.trim()) addCustom.mutate(custom.trim())
        }}
      >
        <Input
          value={custom}
          onChange={(event) => setCustom(event.target.value)}
          placeholder="Add an item by name, e.g. bread"
          aria-label="Add an item by name"
          maxLength={512}
        />
        <Button type="submit" disabled={!custom.trim()} loading={addCustom.isPending}>
          <Plus size={15} /> Add
        </Button>
      </form>

      {!data.items.length ? (
        <EmptyState
          icon={<ShoppingCart size={24} />}
          title="This list is empty"
          description="Use the cart button on Promotions, Search or a product page, or type an item above."
        />
      ) : (
        groups.map((group) => (
          <section key={group.store} aria-label={group.store}>
            <div className="flex items-center justify-between bg-[var(--bg-subtle)] px-4 py-1.5 text-xs font-medium muted">
              <span>{group.store}</span>
              <span className="tnum">{group.subtotal ? money(group.subtotal) : ''}</span>
            </div>
            <ul>
              {group.items.map((item) => (
                <ItemRow
                  key={item.id}
                  item={item}
                  onToggle={() => update.mutate({ itemId: item.id, change: { checked: !item.checked } })}
                  onQuantity={(quantity) => update.mutate({ itemId: item.id, change: { quantity } })}
                  onRemove={() => remove.mutate(item.id)}
                />
              ))}
            </ul>
          </section>
        ))
      )}

      {data.items.length > 0 && (
        <footer className="flex items-center justify-between border-t border-[var(--border)] px-4 py-3">
          <span className="text-sm muted">
            {data.open_count} to buy{data.unpriced_count ? ` · ${data.unpriced_count} without a price` : ''}
          </span>
          <strong className="text-lg tnum">{money(data.total_eur)}</strong>
        </footer>
      )}
    </div>
  )
}

function ItemRow({
  item,
  onToggle,
  onQuantity,
  onRemove,
}: {
  item: ShoppingListItem
  onToggle: () => void
  onQuantity: (quantity: number) => void
  onRemove: () => void
}) {
  const [broken, setBroken] = useState(false)
  const ends = item.available !== false ? endsLabel(item.valid_to) : null
  const changed =
    item.current_price_eur != null &&
    item.price_eur != null &&
    Math.abs(item.current_price_eur - item.price_eur) >= 0.01
  return (
    <li
      className={cn(
        'grid grid-cols-[36px_44px_minmax(0,1fr)_32px] items-center gap-x-2 gap-y-2 border-b border-[var(--border)] px-3 py-3 last:border-0 sm:flex sm:gap-3 sm:px-4 sm:py-2.5',
        item.checked && 'opacity-55',
      )}
    >
      <button
        type="button"
        role="checkbox"
        aria-checked={item.checked}
        aria-label={`${item.checked ? 'Untick' : 'Tick'} ${item.title}`}
        onClick={onToggle}
        className="row-span-2 grid h-9 w-9 shrink-0 self-start place-items-center sm:self-auto"
      >
        <span
          className={cn(
            'grid h-5.5 w-5.5 place-items-center rounded-md border-2 transition-colors',
            item.checked
              ? 'border-[var(--accent-fill)] bg-[var(--accent-fill)] text-[var(--accent-ink)]'
              : 'border-[var(--border-strong)]',
          )}
        >
          {item.checked && <Check size={14} strokeWidth={3} />}
        </span>
      </button>
      <div className="row-span-2 h-11 w-11 shrink-0 self-start overflow-hidden rounded-md bg-[var(--photo-bg)] sm:self-auto">
        {item.image_url && !broken ? (
          <img
            src={item.image_url}
            alt=""
            loading="lazy"
            referrerPolicy="no-referrer"
            onError={() => setBroken(true)}
            className="h-full w-full object-contain"
          />
        ) : (
          <div className="grid h-full place-items-center bg-[var(--bg-subtle)] faint">
            <ImageOff size={14} />
          </div>
        )}
      </div>
      <div className="col-start-3 row-start-1 min-w-0 flex-1">
        <p className={cn('text-sm font-medium leading-snug', item.checked && 'line-through')}>
          {item.url ? (
            <a href={item.url} target="_blank" rel="noreferrer" className="hover:text-[var(--accent)]">
              {item.title} <ExternalLink size={11} className="inline faint" />
            </a>
          ) : (
            item.title
          )}
        </p>
        <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs faint">
          {item.unit && <span>{item.unit}</span>}
          {item.price_eur != null && item.quantity > 1 && (
            <span className="tnum">{money(item.price_eur)} each</span>
          )}
          {item.available === false && <Badge tone="warn">Offer ended</Badge>}
          {ends && <span>{ends}</span>}
          {changed && <span className="text-[var(--accent)] tnum">Now {money(item.current_price_eur)}</span>}
          {item.note && <span>{item.note}</span>}
        </p>
      </div>
      <div className="col-start-3 row-start-2 flex shrink-0 items-center justify-self-start rounded-[var(--radius-control)] border border-[var(--border)]">
        <button
          type="button"
          className="grid h-11 w-11 place-items-center sm:h-8 sm:w-7 disabled:opacity-40"
          onClick={() => onQuantity(item.quantity - 1)}
          disabled={item.quantity <= 1}
          aria-label={`Fewer ${item.title}`}
        >
          <Minus size={13} />
        </button>
        <span className="w-6 text-center text-sm tnum" aria-label="Quantity">
          {item.quantity}
        </span>
        <button
          type="button"
          className="grid h-11 w-11 place-items-center sm:h-8 sm:w-7 disabled:opacity-40"
          onClick={() => onQuantity(item.quantity + 1)}
          disabled={item.quantity >= 999}
          aria-label={`More ${item.title}`}
        >
          <Plus size={13} />
        </button>
      </div>
      <span className="hidden w-20 shrink-0 text-right text-sm font-semibold tnum sm:block">
        {item.price_eur != null ? money(item.price_eur * item.quantity) : '-'}
      </span>
      <Button
        size="icon"
        variant="ghost"
        className="col-start-4 row-start-1 h-8 w-8 shrink-0 self-start sm:self-auto"
        onClick={onRemove}
        aria-label={`Remove ${item.title}`}
      >
        <Trash2 size={14} />
      </Button>
    </li>
  )
}
