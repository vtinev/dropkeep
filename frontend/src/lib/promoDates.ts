import { daysUntil, localDate, regionalLocale } from '@/lib/format'

const dayLabel = (date: Date) =>
  date.toLocaleDateString(regionalLocale(), { weekday: 'short', day: 'numeric', month: 'short' })

const shortLabel = (date: Date) =>
  date.toLocaleDateString(regionalLocale(), { day: 'numeric', month: 'short' })

export function validity(
  from: string | null,
  to: string | null,
): { text: string; tone: 'accent' | 'warn' | 'plain' } | null {
  if (from && daysUntil(from) > 0) {
    return { text: `From ${dayLabel(localDate(from))}`, tone: 'accent' }
  }
  if (!to) return null
  const left = daysUntil(to)
  if (left <= 0) return { text: 'Last day today', tone: 'warn' }
  if (left === 1) return { text: 'Ends tomorrow', tone: 'warn' }
  return { text: `Until ${dayLabel(localDate(to))}`, tone: 'plain' }
}

export function dateRange(from: string | null, to: string | null): string {
  if (from && to) return `${shortLabel(localDate(from))} - ${shortLabel(localDate(to))}`
  if (to) return `Until ${shortLabel(localDate(to))}`
  if (from) return `From ${shortLabel(localDate(from))}`
  return 'Current'
}
