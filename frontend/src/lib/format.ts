import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

// Until the saved preferences load, amounts follow the browser's locale.
let regional = { locale: navigator.language || 'en', currency: 'EUR', rate: 1 as number | null }
let formatter = new Intl.NumberFormat(regional.locale, { style: 'currency', currency: regional.currency })
let compactFormatter = new Intl.NumberFormat(regional.locale, {
  style: 'currency',
  currency: regional.currency,
  maximumFractionDigits: 0,
})

export function setRegionalFormat(value: typeof regional) {
  try {
    const next = new Intl.NumberFormat(value.locale, { style: 'currency', currency: value.currency })
    compactFormatter = new Intl.NumberFormat(value.locale, {
      style: 'currency',
      currency: value.currency,
      maximumFractionDigits: 0,
    })
    formatter = next
    regional = value
    window.dispatchEvent(new Event('dropkeep:regional'))
  } catch {
    /* Retain a working formatter if an older installation has invalid preferences. */
  }
}

/** The locale chosen in Settings, for dates and numbers formatted outside this module. */
export function regionalLocale(): string {
  return regional.locale
}

/** The ISO code of the currency chosen in Settings. */
export function currencyCode(): string {
  return regional.currency
}

/** The chosen currency's symbol ("$", "zł"), or its code where the locale has none. */
export function currencySymbol(): string {
  const part = formatter.formatToParts(0).find((value) => value.type === 'currency')
  return part?.value ?? regional.currency
}

const cents = (value: number) => Math.round(value * 100) / 100

/**
 * Prices are stored and compared in one base currency. Amounts a person types
 * are in their chosen currency, so they cross this boundary in both directions.
 */
export function toBase(value: number): number {
  return cents(value / (regional.rate || 1))
}

export function fromBase(value: number): number {
  return cents(value * (regional.rate || 1))
}

/** An optional typed amount, ready for a base-currency API field. */
export function typedToBase(value: string | number | null | undefined): number | undefined {
  if (value === '' || value === null || value === undefined) return undefined
  const amount = Number(value)
  return Number.isFinite(amount) ? toBase(amount) : undefined
}

/** A stored base-currency amount as text for a form field. */
export function baseToTyped(value: unknown): string {
  if (value === '' || value === null || value === undefined) return ''
  const amount = Number(value)
  return Number.isFinite(amount) ? String(fromBase(amount)) : ''
}

/**
 * Many locales group digits with a no-break space, which a monospace font draws a full digit
 * wide ("65  880"). Its narrow no-break space is half as wide and still never breaks a line.
 */
function tight(text: string): string {
  return text.replace(/(\d)\u00a0(?=\d)/g, '$1\u202f')
}

/** "$265K", "$1.2M": short enough for a map label. */
export function compactMoney(value: number | null | undefined): string {
  if (value === null || value === undefined || regional.rate === null) return '-'
  try {
    return tight(
      new Intl.NumberFormat(regional.locale, {
        style: 'currency',
        currency: regional.currency,
        notation: 'compact',
        maximumFractionDigits: 1,
      }).format(value * regional.rate),
    )
  } catch {
    return tight(compactFormatter.format(value * regional.rate))
  }
}

export function money(value: number | null | undefined, compact = false): string {
  if (value === null || value === undefined || regional.rate === null) return '-'
  return tight((compact ? compactFormatter : formatter).format(value * regional.rate))
}

export function num(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined) return '-'
  return tight(value.toLocaleString(regional.locale, { maximumFractionDigits: digits }))
}

/** A "YYYY-MM-DD" day as local midnight; `new Date(iso)` would read it as UTC. */
export function localDate(iso: string): Date {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number)
  return new Date(y, m - 1, d)
}

/** Whole days from today to a "YYYY-MM-DD" day; negative once it has passed. */
export function daysUntil(iso: string): number {
  const now = new Date()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  return Math.round((localDate(iso).getTime() - today.getTime()) / 86_400_000)
}

/** The list name for items with no store. */
export const NO_STORE = 'Other'

/** The API stores UTC without a zone suffix; without this, browsers read it as local time. */
export function parseApiDate(iso: string): Date {
  return new Date(/T\d{2}:\d{2}/.test(iso) && !/(Z|[+-]\d{2}:?\d{2})$/.test(iso) ? `${iso}Z` : iso)
}

/** Compact relative time: the exact timestamp is rarely what you want here. */
export function ago(iso: string | null | undefined): string {
  if (!iso) return 'never'
  const then = parseApiDate(iso).getTime()
  const seconds = Math.round((Date.now() - then) / 1000)
  if (Number.isNaN(seconds)) return '-'
  if (seconds < 60) return 'just now'
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`
  if (seconds < 604800) return `${Math.floor(seconds / 86400)}d ago`
  return parseApiDate(iso).toLocaleDateString(regional.locale, { day: 'numeric', month: 'short' })
}

export function dateLabel(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleDateString(regional.locale, { day: 'numeric', month: 'short' })
}

export const CONDITION_LABELS: Record<string, string> = {
  new: 'New',
  used: 'Used',
  refurbished: 'Refurbished',
  unknown: '',
}

export const PROPERTY_LABELS: Record<string, string> = {
  apartment: 'Apartment',
  studio: 'Studio',
  maisonette: 'Maisonette',
  house: 'House',
  villa: 'Villa',
  plot: 'Plot',
  land: 'Land',
  shop: 'Shop',
  office: 'Office',
  warehouse: 'Warehouse',
  garage: 'Garage',
  house_floor: 'Floor of a house',
}

/*
  Categorical series colours: a fixed, validated order, assigned by slot rather
  than generated per series. Both columns pass CVD and normal-vision separation
  against their own surface (checked with the palette validator), so a colour is
  never invented for an extra series - past the eighth, series fold into "Other".
*/
const SERIES_LIGHT = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#4a3aa7', '#e34948']
const SERIES_DARK = ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181', '#008300', '#9085e9', '#e66767']
export const SERIES_OTHER = { light: '#6b7280', dark: '#9ca3af' }

export function seriesPalette(dark: boolean): string[] {
  return dark ? SERIES_DARK : SERIES_LIGHT
}

/**
 * Stable slug -> colour map.
 *
 * Built from the *complete* set of series so that hiding one in the legend
 * never repaints the others: colour follows the entity, not its rank.
 */
export function buildColorMap(allSlugs: string[], dark: boolean): Record<string, string> {
  const palette = seriesPalette(dark)
  const other = dark ? SERIES_OTHER.dark : SERIES_OTHER.light
  const map: Record<string, string> = {}
  ;[...new Set(allSlugs)].sort().forEach((slug, index) => {
    map[slug] = index < palette.length ? palette[index] : other
  })
  return map
}

/** "Published today", "Published 3 days ago", "Published 12 Nov": classifieds often print only a day. */
export function publishedLabel(iso: string | null | undefined): string | null {
  if (!iso) return null
  const then = parseApiDate(iso)
  if (Number.isNaN(then.getTime())) return null
  const startOf = (date: Date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
  const days = Math.round((startOf(new Date()) - startOf(then)) / 86_400_000)
  if (days <= 0) return 'Published today'
  if (days === 1) return 'Published yesterday'
  if (days < 7) return `Published ${days} days ago`
  const sameYear = then.getFullYear() === new Date().getFullYear()
  return `Published ${then.toLocaleDateString(regional.locale, {
    day: 'numeric',
    month: 'short',
    ...(sameYear ? {} : { year: 'numeric' }),
  })}`
}

/** Days since an ISO date, or Infinity when it is missing. */
export function daysSince(iso: string | null | undefined): number {
  if (!iso) return Infinity
  const then = parseApiDate(iso).getTime()
  return Number.isNaN(then) ? Infinity : (Date.now() - then) / 86_400_000
}
