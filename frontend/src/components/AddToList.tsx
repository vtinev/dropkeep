/**
 * "Add to shopping list" button used on every product card.
 *
 * One click opens a small menu of the lists: tick a list to add the item,
 * untick to remove it, or type a name to create a list and add in one go.
 * The menu is portalled to <body> so cards with overflow-hidden do not clip it.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties, MouseEvent as ReactMouseEvent, RefObject } from 'react'
import { createPortal } from 'react-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, ListChecks, Plus, ShoppingCart } from 'lucide-react'
import { api } from '@/lib/api'
import type { ShoppingIndexEntry, ShoppingItemInput, ShoppingKind } from '@/lib/api'
import { cn, money } from '@/lib/format'
import { Button, Spinner, useToast } from '@/components/ui'

export type ListTarget =
  | {
      kind: Exclude<ShoppingKind, 'custom'>
      ref_id: number
      /** Shown in toasts; the server snapshots the real fields itself. */
      title: string
    }
  | {
      /** A live search result with no stored row yet, saved as a snapshot and matched by
       * link; or, without a link, a plain line of text such as "olive oil". */
      kind: 'custom'
      title: string
      url?: string | null
      store?: string | null
      price_eur?: number | null
      image_url?: string | null
    }

const MENU_WIDTH = 256

/** Lists that already hold this target, from one shared query for the whole page. */
export function useShoppingIndex() {
  return useQuery({ queryKey: ['shopping-index'], queryFn: api.shoppingIndex, staleTime: 30_000 })
}

function entriesFor(index: ShoppingIndexEntry[] | undefined, target: ListTarget) {
  return (index ?? []).filter((e) =>
    target.kind === 'custom'
      ? !!target.url && e.kind === 'custom' && e.url === target.url
      : e.kind === target.kind && e.ref_id === target.ref_id,
  )
}

function itemBody(target: ListTarget): ShoppingItemInput {
  if (target.kind !== 'custom') return { kind: target.kind, ref_id: target.ref_id, title: target.title }
  const image = target.image_url && /^https?:\/\//i.test(target.image_url) ? target.image_url : null
  return {
    kind: 'custom',
    title: target.title,
    url: target.url ?? null,
    store: target.store ?? null,
    price_eur: target.price_eur ?? null,
    image_url: image,
  }
}

export function AddToListButton({
  target,
  variant = 'icon',
  label: buttonLabel,
  className,
}: {
  target: ListTarget
  /** Text for the button variant, in place of "Add to list". */
  label?: string
  /** icon: a round overlay button for cards; button: a labelled button for headers and rows. */
  variant?: 'icon' | 'button'
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const anchor = useRef<HTMLButtonElement>(null)
  const index = useShoppingIndex()
  const onLists = entriesFor(index.data, target)
  const added = onLists.length > 0

  const toggle = (event: ReactMouseEvent) => {
    // Cards are often links; the button must not follow them.
    event.preventDefault()
    event.stopPropagation()
    setOpen((value) => !value)
  }

  const label = added
    ? `On ${onLists.length === 1 ? 'a shopping list' : `${onLists.length} shopping lists`}`
    : 'Add to shopping list'
  return (
    <>
      {variant === 'icon' ? (
        <button
          ref={anchor}
          type="button"
          onClick={toggle}
          aria-label={label}
          aria-haspopup="menu"
          aria-expanded={open}
          title={label}
          className={cn(
            'grid h-9 w-9 place-items-center rounded-full border shadow-sm backdrop-blur transition-colors',
            added
              ? 'border-[var(--accent-fill)] bg-[var(--accent-fill)] text-[var(--accent-ink)]'
              : 'border-[var(--border)] bg-[var(--surface)]/90 text-[var(--text)] hover:border-[var(--accent)] hover:text-[var(--accent)]',
            className,
          )}
        >
          {added ? <ListChecks size={16} /> : <ShoppingCart size={16} />}
        </button>
      ) : (
        <Button
          ref={anchor}
          type="button"
          onClick={toggle}
          aria-haspopup="menu"
          aria-expanded={open}
          className={className}
        >
          {added ? <ListChecks size={15} className="text-[var(--accent)]" /> : <ShoppingCart size={15} />}
          {added ? 'On list' : (buttonLabel ?? 'Add to list')}
        </Button>
      )}
      {open && <ListMenu target={target} anchor={anchor} onClose={() => setOpen(false)} />}
    </>
  )
}

function ListMenu({
  target,
  anchor,
  onClose,
}: {
  target: ListTarget
  anchor: RefObject<HTMLButtonElement | null>
  onClose: () => void
}) {
  const client = useQueryClient()
  const toast = useToast()
  const menu = useRef<HTMLDivElement>(null)
  // Phones get a bottom sheet: an anchored popover would sit under the
  // on-screen keyboard. Decided once per opening so it does not flip mid-typing.
  const [sheet] = useState(() => window.matchMedia('(max-width: 639px)').matches)
  const [style, setStyle] = useState<CSSProperties>({ top: -9999, left: -9999, width: MENU_WIDTH })
  const [name, setName] = useState('')
  const lists = useQuery({ queryKey: ['shopping-lists'], queryFn: api.shoppingLists })
  const index = useShoppingIndex()
  const onLists = useMemo(() => entriesFor(index.data, target), [index.data, target])

  // Follow the anchor (desktop) or the visible viewport above the keyboard
  // (phone). Scrolling and resizing reposition the menu; they must not close
  // it, because focusing the name field on a phone opens the keyboard, which
  // resizes and scrolls the page.
  const place = useCallback(() => {
    const viewport = window.visualViewport
    const visibleHeight = viewport?.height ?? window.innerHeight
    const visibleTop = viewport?.offsetTop ?? 0
    if (sheet) {
      const bottom = Math.max(0, window.innerHeight - (visibleTop + visibleHeight)) + 8
      setStyle({ left: 8, right: 8, bottom, maxHeight: Math.max(160, visibleHeight - 16) })
      return
    }
    const rect = anchor.current?.getBoundingClientRect()
    if (!rect) return
    const height = menu.current?.offsetHeight ?? 240
    const left = Math.min(Math.max(8, rect.right - MENU_WIDTH), window.innerWidth - MENU_WIDTH - 8)
    const below = rect.bottom + 6
    const top =
      below + height > visibleTop + visibleHeight - 8
        ? Math.max(visibleTop + 8, rect.top - height - 6)
        : below
    setStyle({ top, left, width: MENU_WIDTH })
  }, [anchor, sheet])

  useLayoutEffect(place, [place, lists.data?.length])

  useEffect(() => {
    const onDown = (event: MouseEvent | TouchEvent) => {
      const node = event.target as Node
      if (menu.current?.contains(node) || anchor.current?.contains(node)) return
      onClose()
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose()
        anchor.current?.focus()
      }
    }
    const viewport = window.visualViewport
    document.addEventListener('mousedown', onDown)
    document.addEventListener('touchstart', onDown)
    document.addEventListener('keydown', onKey)
    window.addEventListener('scroll', place, true)
    window.addEventListener('resize', place)
    viewport?.addEventListener('resize', place)
    viewport?.addEventListener('scroll', place)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('touchstart', onDown)
      document.removeEventListener('keydown', onKey)
      window.removeEventListener('scroll', place, true)
      window.removeEventListener('resize', place)
      viewport?.removeEventListener('resize', place)
      viewport?.removeEventListener('scroll', place)
    }
  }, [anchor, onClose, place])

  const refresh = (listId?: number) => {
    void client.invalidateQueries({ queryKey: ['shopping-index'] })
    void client.invalidateQueries({ queryKey: ['shopping-lists'] })
    if (listId) void client.invalidateQueries({ queryKey: ['shopping-list', listId] })
  }

  const add = useMutation({
    mutationFn: async ({ listId }: { listId: number; listName: string }) =>
      api.addShoppingItem(listId, itemBody(target)),
    onSuccess: (result, { listId, listName }) => {
      refresh(listId)
      toast(result.merged ? `${listName}: now ${result.item.quantity} ×` : `Added to ${listName}`)
    },
    onError: (error) => toast(error.message, 'error'),
  })
  const remove = useMutation({
    mutationFn: async ({ listId, itemId }: { listId: number; itemId: number; listName: string }) =>
      api.deleteShoppingItem(listId, itemId),
    onSuccess: (_, { listId, listName }) => {
      refresh(listId)
      toast(`Removed from ${listName}`)
    },
    onError: (error) => toast(error.message, 'error'),
  })
  const create = useMutation({
    mutationFn: async (listName: string) => {
      const created = await api.createShoppingList(listName)
      await api.addShoppingItem(created.id, itemBody(target))
      return created
    },
    onSuccess: (created) => {
      setName('')
      refresh(created.id)
      toast(`Added to new list ${created.name}`)
    },
    onError: (error) => toast(error.message, 'error'),
  })

  const busy = add.isPending || remove.isPending || create.isPending
  const noLists = lists.data && lists.data.length === 0

  return createPortal(
    <>
      {sheet && <div className="fixed inset-0 z-[69] bg-[var(--backdrop)]" aria-hidden onClick={onClose} />}
      <div
        ref={menu}
        role="menu"
        aria-label={`Shopping lists for ${target.title}`}
        onClick={(event) => event.stopPropagation()}
        style={style}
        className={cn(
          'surface fade-in fixed z-[70] flex flex-col overflow-hidden shadow-[var(--shadow-pop)]',
          sheet && 'rounded-2xl',
        )}
      >
        <p className="border-b border-[var(--border)] px-3 py-2 text-xs font-medium muted">
          {sheet && (
            <span className="mb-1 block truncate text-sm font-medium text-[var(--text)]">{target.title}</span>
          )}
          {onLists.length ? 'On your lists' : 'Add to shopping list'}
        </p>
        <div className={cn('overflow-y-auto py-1', sheet ? 'min-h-0 flex-1' : 'max-h-64')}>
          {lists.isPending && (
            <p className="flex items-center gap-2 px-3 py-2 text-sm faint">
              <Spinner /> Loading lists…
            </p>
          )}
          {noLists && <p className="px-3 py-2 text-sm faint">No lists yet. Name one below.</p>}
          {lists.data?.map((list) => {
            const entry = onLists.find((e) => e.list_id === list.id)
            return (
              <button
                key={list.id}
                type="button"
                role="menuitemcheckbox"
                aria-checked={!!entry}
                disabled={busy}
                onClick={() =>
                  entry
                    ? remove.mutate({ listId: list.id, itemId: entry.item_id, listName: list.name })
                    : add.mutate({ listId: list.id, listName: list.name })
                }
                className={cn(
                  'flex w-full items-center gap-2.5 px-3 text-left text-sm transition-colors hover:bg-[var(--surface-hover)] disabled:opacity-60',
                  sheet ? 'py-3' : 'py-2',
                )}
              >
                <span
                  className={cn(
                    'grid h-4.5 w-4.5 shrink-0 place-items-center rounded border',
                    entry
                      ? 'border-[var(--accent-fill)] bg-[var(--accent-fill)] text-[var(--accent-ink)]'
                      : 'border-[var(--border-strong)]',
                  )}
                >
                  {entry && <Check size={12} strokeWidth={3} />}
                </span>
                <span className="min-w-0 flex-1 truncate">{list.name}</span>
                <span className="shrink-0 text-xs faint tnum">
                  {list.open_count}
                  {list.total_eur ? ` · ${money(list.total_eur)}` : ''}
                </span>
              </button>
            )
          })}
        </div>
        <form
          className="flex gap-1.5 border-t border-[var(--border)] p-2"
          onSubmit={(event) => {
            event.preventDefault()
            const value = name.trim()
            if (value) create.mutate(value)
          }}
        >
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder={noLists ? 'e.g. Weekly groceries' : 'New list'}
            aria-label="New list name"
            maxLength={120}
            autoFocus={!!noLists && !sheet}
            enterKeyHint="done"
            className={cn(
              'min-w-0 flex-1 rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface)] px-2 focus:border-[var(--accent)]',
              // 16px stops iOS zooming the page when the field is focused.
              sheet ? 'h-10 text-base' : 'h-8 text-sm',
            )}
          />
          <Button
            type="submit"
            size="sm"
            variant="primary"
            disabled={!name.trim()}
            loading={create.isPending}
            aria-label="Create list and add"
            className={sheet ? 'h-10 w-10' : undefined}
          >
            {!create.isPending && <Plus size={14} />}
          </Button>
        </form>
      </div>
    </>,
    document.body,
  )
}
