import type { Notification } from '@/lib/api'
import { money, num } from '@/lib/format'

export type AlertTone = 'ok' | 'bad' | 'neutral'

/** A plain-language headline and one detail line for an alert, built from its payload. */
export function describeAlert(alert: Notification): { title: string; detail: string; tone: AlertTone } {
  const p = alert.payload as Record<string, unknown>
  const text = (key: string) => (p[key] == null || p[key] === 'None' ? null : String(p[key]))
  const amount = (key: string) => {
    const value = text(key)
    return value == null || Number.isNaN(Number(value)) ? null : Number(value)
  }

  if (alert.event === 'source_health')
    return describeHealth(text('text') ?? '', text('source') ?? 'source', text('state'))

  if (alert.event === 'promotions') {
    const fresh = amount('new') ?? 0
    const count = fresh || (amount('total') ?? 0)
    return {
      title: `${text('watch_name') ?? 'Promotion alert'}: ${num(count)}${fresh ? ' new' : ''} ${count === 1 ? 'promotion' : 'promotions'}`,
      detail: firstItems(p.items),
      tone: 'neutral',
    }
  }

  const title = text('title') ?? text('watch_name') ?? 'Watch update'
  const price = amount('price_eur')
  const old = amount('old_price_eur')
  const drop = amount('drop_pct')
  const area = amount('area_m2')
  const parts: (string | null)[] = []
  if (alert.event === 'price_drop')
    parts.push(
      drop != null
        ? `Down ${num(drop, drop < 10 ? 1 : 0)}%${old != null && price != null ? ` from ${money(old)} to ${money(price)}` : ''}`
        : price != null
          ? `Price dropped to ${money(price)}`
          : 'Price dropped',
    )
  else if (alert.event === 'restock') parts.push(`Back in stock${price != null ? ` at ${money(price)}` : ''}`)
  else if (alert.event === 'new_listing' || alert.event === 'new_offer')
    parts.push(
      `New ${alert.event === 'new_offer' ? 'offer' : 'listing'}${price != null ? ` at ${money(price)}` : ''}`,
    )
  else if (price != null) parts.push(money(price))
  parts.push(text('location')?.trim() || null, area != null ? `${num(area)} m²` : null)
  const watch = text('watch_name')
  if (watch && watch !== title) parts.push(`for ${watch}`)
  return {
    title,
    detail: parts.filter(Boolean).join(', '),
    tone: alert.event === 'price_drop' || alert.event === 'restock' ? 'ok' : 'neutral',
  }
}

function unescape(value: string): string {
  return value
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#x27;|&#39;/g, "'")
    .replace(/&amp;/g, '&')
}

function describeHealth(raw: string, slug: string, state: string | null) {
  const plain = unescape(raw.replace(/<[^>]+>/g, ''))
  const bold = /<b>(.*?)<\/b>/.exec(raw)?.[1]
  const name = bold ? unescape(bold) : slug.charAt(0).toUpperCase() + slug.slice(1)
  if (state === 'recovered') {
    const items = /\((\d+) items?\)/.exec(plain)?.[1]
    return {
      title: `${name} is working again`,
      detail:
        items === '0'
          ? 'The last run finished without errors but found no items.'
          : items != null
            ? `The last run found ${num(Number(items))} ${items === '1' ? 'item' : 'items'}.`
            : 'The last run worked.',
      tone: 'ok' as const,
    }
  }
  const problem = /looks broken: ([\s\S]*?) \((\d+) runs in a row\)/.exec(plain)
  // "RuntimeError: pazaruvaj: blocked by ..." becomes "Blocked by ..."
  let reason = (problem?.[1] ?? '')
    .replace(/^[A-Za-z]+(Error|Exception):\s*/, '')
    .replace(new RegExp(`^${slug.replace(/[^\w-]/g, '')}:\\s*`, 'i'), '')
  if (reason) reason = reason.charAt(0).toUpperCase() + reason.slice(1)
  const lastGood = /Last good run: ([^\n]+?)\.?(\n|$)/.exec(plain)?.[1]
  const detail = [
    reason && `${reason}${problem ? `, ${problem[2]} runs in a row` : ''}.`,
    lastGood && `Last worked ${lastGood}.`,
  ]
    .filter(Boolean)
    .join(' ')
  return { title: `${name} stopped working`, detail: detail || 'Its last runs failed.', tone: 'bad' as const }
}

function firstItems(items: unknown): string {
  if (!Array.isArray(items)) return ''
  return items
    .slice(0, 3)
    .map((item) => (item && typeof item === 'object' && 'title' in item ? String(item.title) : null))
    .filter(Boolean)
    .join(', ')
}
