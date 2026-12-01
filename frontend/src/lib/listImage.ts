import type { ShoppingListDetail, ShoppingListItem } from '@/lib/api'
import { localDate, money, NO_STORE, regionalLocale } from '@/lib/format'

/**
 * A shopping list drawn as a PNG for sharing in chat apps: phone-width, light
 * background, one block per store, big prices. Only items still to buy are
 * drawn (all of them when everything is ticked).
 */

const WIDTH = 1080
const PAD = 56
const THUMB = 112
const BOX = 40
const GAP = 24
const PRICE_COL = 210

const C = {
  bg: '#ffffff',
  band: '#f3f5f9',
  text: '#141a29',
  muted: '#5d6577',
  faint: '#8a92a3',
  line: '#e3e7ee',
  accent: '#2f55d4',
  box: '#b8c0cf',
  thumb: '#f1f3f7',
}

const until = (iso: string | null) =>
  iso
    ? `until ${localDate(iso).toLocaleDateString(regionalLocale(), { day: '2-digit', month: '2-digit' })}`
    : null

type Group = { store: string; items: ShoppingListItem[]; subtotal: number }

export function shareGroups(list: ShoppingListDetail): Group[] {
  const open = list.items.filter((i) => !i.checked)
  const items = open.length ? open : list.items
  const map = new Map<string, ShoppingListItem[]>()
  for (const item of [...items].sort((a, b) => a.position - b.position)) {
    const key = item.store || NO_STORE
    map.set(key, [...(map.get(key) ?? []), item])
  }
  return [...map.entries()]
    .map(([store, members]) => ({
      store,
      items: members,
      subtotal: members.reduce((sum, i) => sum + (i.price_eur ?? 0) * i.quantity, 0),
    }))
    .sort(
      (a, b) => Number(a.store === NO_STORE) - Number(b.store === NO_STORE) || a.store.localeCompare(b.store),
    )
}

/** Word-wrap `text` to `width`, at most `max` lines; the last one ends in "…" when cut. */
export function wrap(measure: (s: string) => number, text: string, width: number, max: number): string[] {
  const words = text.split(/\s+/).filter(Boolean)
  const lines: string[] = []
  let line = ''
  let used = 0
  for (const word of words) {
    const next = line ? `${line} ${word}` : word
    if (measure(next) <= width || !line) {
      line = next
      used += 1
      continue
    }
    lines.push(line)
    if (lines.length === max) break
    line = word
    used += 1
  }
  if (lines.length < max && line) lines.push(line)
  const last = lines.length - 1
  if (last >= 0 && (used < words.length || measure(lines[last]) > width)) {
    let text = lines[last]
    while (text && measure(`${text}…`) > width) text = text.slice(0, -1)
    lines[last] = `${text.trimEnd()}…`
  }
  return lines
}

function loadImage(src: string, timeout = 3000): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    const img = new Image()
    // Other shops' pictures only reach a canvas when they allow CORS; the
    // rest get a placeholder rather than a tainted, unexportable canvas.
    if (new URL(src, location.href).origin !== location.origin) img.crossOrigin = 'anonymous'
    img.referrerPolicy = 'no-referrer'
    const timer = setTimeout(() => resolve(null), timeout)
    img.onload = () => {
      clearTimeout(timer)
      resolve(img)
    }
    img.onerror = () => {
      clearTimeout(timer)
      resolve(null)
    }
    img.src = src
  })
}

function roundRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  ctx.beginPath()
  ctx.roundRect(x, y, w, h, r)
}

export async function renderListImage(list: ShoppingListDetail): Promise<Blob> {
  await document.fonts?.ready
  const family = getComputedStyle(document.body).fontFamily || 'system-ui, sans-serif'
  const font = (size: number, weight = 400) => `${weight} ${size}px ${family}`
  const groups = shareGroups(list)
  const items = groups.flatMap((g) => g.items)
  const pictures = new Map<number, HTMLImageElement | null>()
  await Promise.all(
    items.map(async (item) => {
      pictures.set(item.id, item.image_url ? await loadImage(item.image_url) : null)
    }),
  )
  const withPictures = items.some((i) => pictures.get(i.id))

  const canvas = document.createElement('canvas')
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('Canvas is not available')
  const measureWith = (f: string) => (s: string) => {
    ctx.font = f
    return ctx.measureText(s).width
  }

  // Layout first, so the canvas can be sized before drawing.
  const textX = PAD + BOX + GAP + (withPictures ? THUMB + GAP : 0)
  const textWidth = WIDTH - PAD - PRICE_COL - textX
  const titleFont = font(34, 600)
  type Row = { item: ShoppingListItem; lines: string[]; meta: string; height: number }
  const layout = groups.map((group) => ({
    ...group,
    rows: group.items.map((item): Row => {
      const title = item.quantity > 1 ? `${item.quantity}× ${item.title}` : item.title
      const lines = wrap(measureWith(titleFont), title, textWidth, 3)
      const meta = [
        item.unit,
        item.price_eur != null && item.quantity > 1 ? `${money(item.price_eur)} each` : null,
        item.available === false ? 'offer ended' : until(item.valid_to),
      ]
        .filter(Boolean)
        .join('  ·  ')
      const text = lines.length * 44 + (meta ? 38 : 0)
      return { item, lines, meta, height: Math.max(withPictures ? THUMB : BOX, text) + 40 }
    }),
  }))
  const headerHeight = 200
  const groupHead = 76
  const footerHeight = 190
  const height =
    headerHeight +
    layout.reduce((sum, g) => sum + groupHead + g.rows.reduce((s, r) => s + r.height, 0) + 20, 0) +
    footerHeight

  canvas.width = WIDTH
  canvas.height = height
  ctx.fillStyle = C.bg
  ctx.fillRect(0, 0, WIDTH, height)
  ctx.fillStyle = C.accent
  ctx.fillRect(0, 0, WIDTH, 10)
  ctx.textBaseline = 'alphabetic'

  // Header: list name, date and count.
  ctx.fillStyle = C.text
  ctx.font = font(58, 700)
  ctx.fillText(wrap(measureWith(font(58, 700)), list.name, WIDTH - 2 * PAD, 1)[0] ?? '', PAD, 106)
  const count = items.length === 1 ? '1 item' : `${items.length} items`
  const now = new Date()
  const today =
    [now.getDate(), now.getMonth() + 1].map((n) => String(n).padStart(2, '0')).join('.') +
    `.${now.getFullYear()}`
  ctx.fillStyle = C.muted
  ctx.font = font(30)
  ctx.fillText(`${count}  ·  ${today}`, PAD, 156)

  let y = headerHeight
  for (const group of layout) {
    // Store band.
    ctx.fillStyle = C.band
    roundRect(ctx, PAD - 20, y, WIDTH - 2 * PAD + 40, 60, 14)
    ctx.fill()
    ctx.fillStyle = C.accent
    ctx.beginPath()
    ctx.arc(PAD + 6, y + 30, 7, 0, Math.PI * 2)
    ctx.fill()
    ctx.fillStyle = C.text
    ctx.font = font(30, 700)
    ctx.fillText(group.store, PAD + 28, y + 41)
    if (group.subtotal) {
      ctx.font = font(30, 600)
      ctx.fillStyle = C.muted
      ctx.textAlign = 'right'
      ctx.fillText(money(group.subtotal), WIDTH - PAD, y + 41)
      ctx.textAlign = 'left'
    }
    y += groupHead

    group.rows.forEach((row, index) => {
      const middle = y + row.height / 2
      // An empty tick box to mark off in the store.
      ctx.strokeStyle = C.box
      ctx.lineWidth = 3
      roundRect(ctx, PAD, middle - BOX / 2, BOX, BOX, 9)
      ctx.stroke()
      if (withPictures) {
        const x = PAD + BOX + GAP
        const top = middle - THUMB / 2
        ctx.fillStyle = C.thumb
        roundRect(ctx, x, top, THUMB, THUMB, 16)
        ctx.fill()
        const picture = pictures.get(row.item.id)
        if (picture) {
          ctx.save()
          roundRect(ctx, x, top, THUMB, THUMB, 16)
          ctx.clip()
          ctx.fillStyle = '#fff'
          ctx.fillRect(x, top, THUMB, THUMB)
          const scale = Math.min(THUMB / picture.naturalWidth, THUMB / picture.naturalHeight)
          const w = picture.naturalWidth * scale
          const h = picture.naturalHeight * scale
          ctx.drawImage(picture, x + (THUMB - w) / 2, top + (THUMB - h) / 2, w, h)
          ctx.restore()
        }
      }
      // Title and details, centred on the row.
      const textHeight = row.lines.length * 44 + (row.meta ? 38 : 0)
      let ty = middle - textHeight / 2 + 34
      ctx.fillStyle = C.text
      ctx.font = titleFont
      for (const line of row.lines) {
        ctx.fillText(line, textX, ty)
        ty += 44
      }
      if (row.meta) {
        ctx.fillStyle = C.faint
        ctx.font = font(26)
        ctx.fillText(wrap(measureWith(font(26)), row.meta, textWidth, 1)[0] ?? '', textX, ty - 4)
      }
      // Price on the right; the old price struck through under it.
      const { price_eur: price, old_price_eur: old, quantity } = row.item
      ctx.textAlign = 'right'
      if (price != null) {
        const hasOld = old != null && old > price
        ctx.fillStyle = C.text
        ctx.font = font(38, 700)
        ctx.fillText(money(price * quantity), WIDTH - PAD, middle + (hasOld ? 0 : 13))
        if (hasOld) {
          ctx.fillStyle = C.faint
          ctx.font = font(26)
          const was = money(old * quantity)
          ctx.fillText(was, WIDTH - PAD, middle + 38)
          const w = ctx.measureText(was).width
          ctx.fillRect(WIDTH - PAD - w, middle + 29, w, 2)
        }
      }
      ctx.textAlign = 'left'
      y += row.height
      if (index < group.rows.length - 1) {
        ctx.fillStyle = C.line
        ctx.fillRect(textX, y, WIDTH - PAD - textX, 2)
      }
    })
    y += 20
  }

  // Footer: the total.
  y += 14
  ctx.fillStyle = C.text
  ctx.fillRect(PAD, y, WIDTH - 2 * PAD, 3)
  const total = items.reduce((sum, i) => sum + (i.price_eur ?? 0) * i.quantity, 0)
  const unpriced = items.filter((i) => i.price_eur == null).length
  ctx.font = font(36, 600)
  ctx.fillText('Total', PAD, y + 74)
  ctx.textAlign = 'right'
  ctx.font = font(56, 800)
  ctx.fillText(money(total), WIDTH - PAD, y + 82)
  ctx.textAlign = 'left'
  ctx.fillStyle = C.faint
  ctx.font = font(24)
  ctx.fillText(unpriced ? `+ ${unpriced} without a price  ·  PriceWatch` : 'PriceWatch', PAD, y + 128)

  return new Promise((resolve, reject) =>
    canvas.toBlob(
      (blob) => (blob ? resolve(blob) : reject(new Error('Could not draw the list'))),
      'image/png',
    ),
  )
}

export function listFileName(name: string): string {
  const slug = name
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, '-')
    .replace(/^-|-$/g, '')
  return `${slug || 'shopping-list'}.png`
}

/** Opens the phone's share sheet with the picture, or downloads it where
 * files cannot be shared (desktop browsers). Call it straight from the tap:
 * the share sheet only opens within a few seconds of one, so the picture
 * should be drawn beforehand. */
export async function shareListImage(
  blob: Blob,
  name: string,
): Promise<'shared' | 'downloaded' | 'cancelled'> {
  const file = new File([blob], listFileName(name), { type: 'image/png' })
  if (navigator.canShare?.({ files: [file] })) {
    try {
      await navigator.share({ files: [file], title: name })
      return 'shared'
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') return 'cancelled'
      // Some browsers refuse once the drawing took too long; download instead.
    }
  }
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = file.name
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
  return 'downloaded'
}
