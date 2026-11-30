import { daysUntil, localDate } from '@/lib/format'

const dayFormat = new Intl.DateTimeFormat('en-GB', {
  weekday: 'short',
  day: 'numeric',
  month: 'short',
})

const shortFormat = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' })

export function validity(
  from: string | null,
  to: string | null,
): { text: string; tone: 'accent' | 'warn' | 'plain' } | null {
  if (from && daysUntil(from) > 0) {
    return { text: `From ${dayFormat.format(localDate(from))}`, tone: 'accent' }
  }
  if (!to) return null
  const left = daysUntil(to)
  if (left <= 0) return { text: 'Last day today', tone: 'warn' }
  if (left === 1) return { text: 'Ends tomorrow', tone: 'warn' }
  return { text: `Until ${dayFormat.format(localDate(to))}`, tone: 'plain' }
}

export function dateRange(from: string | null, to: string | null): string {
  if (from && to) return `${shortFormat.format(localDate(from))} - ${shortFormat.format(localDate(to))}`
  if (to) return `Until ${shortFormat.format(localDate(to))}`
  if (from) return `From ${shortFormat.format(localDate(from))}`
  return 'Current'
}
