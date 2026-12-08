import { useMemo, useState } from 'react'
import type { ComponentType, KeyboardEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Car,
  Clock,
  Flower2,
  Hammer,
  Package,
  PawPrint,
  Plus,
  Send,
  Shirt,
  ShoppingBasket,
  Sofa,
  SprayCan,
  ToyBrick,
  Tv,
  Wine,
  X,
} from 'lucide-react'
import { Button, Checkbox, Input, Modal, SegmentedControl, Select, useToast } from '@/components/ui'
import { api, ApiError } from '@/lib/api'
import type { PromoCriteria, PromoSchedule, Watch } from '@/lib/api'
import { baseToTyped, currencySymbol, money, typedToBase } from '@/lib/format'
import { Chip, readableError, Section, TelegramWarning } from '@/components/watchParts'
import { useDebounced } from '@/lib/hooks'

export const CATEGORY_ICONS: Record<string, ComponentType<{ size?: number; className?: string }>> = {
  groceries: ShoppingBasket,
  drinks: Wine,
  household: SprayCan,
  diy: Hammer,
  garden: Flower2,
  home: Sofa,
  electronics: Tv,
  clothing: Shirt,
  kids: ToyBrick,
  pets: PawPrint,
  auto: Car,
  other: Package,
}

/** "кафе, -кафеварка" → keywords ["кафе"], exclude ["кафеварка"]. */
function splitTerms(raw: string): { keywords: string[]; exclude: string[] } {
  const parts = raw
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean)
  return {
    keywords: parts.filter((p) => !/^[-−]/.test(p)),
    exclude: parts
      .filter((p) => /^[-−]/.test(p))
      .map((p) => p.replace(/^[-−]+/, '').trim())
      .filter(Boolean),
  }
}

function merge(list: string[], extra: string[]): string[] {
  const seen = new Set(list.map((k) => k.toLowerCase()))
  const out = [...list]
  for (const item of extra) {
    if (!seen.has(item.toLowerCase())) {
      seen.add(item.toLowerCase())
      out.push(item)
    }
  }
  return out.slice(0, 20)
}

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const DEFAULT_SCHEDULE: PromoSchedule = { mode: 'daily', times: ['08:00'], days: [0, 1, 2, 3, 4, 5, 6] }

function toCriteria(raw: Partial<PromoCriteria> | Record<string, unknown> | undefined): PromoCriteria {
  const criteria = (raw ?? {}) as Partial<PromoCriteria>
  return {
    keywords: criteria.keywords ?? [],
    exclude: criteria.exclude ?? [],
    chains: criteria.chains ?? [],
    categories: criteria.categories ?? [],
    min_discount: criteria.min_discount ?? null,
    max_price_eur: criteria.max_price_eur ?? null,
    hide_card_only: criteria.hide_card_only ?? false,
    skip_suspicious: criteria.skip_suspicious ?? false,
    only_new: criteria.only_new ?? true,
    schedule: { ...DEFAULT_SCHEDULE, ...(criteria.schedule ?? {}) },
  }
}

/** Human summary of when the alert fires, shared with the Watches list. */
export function scheduleLabel(schedule: PromoSchedule | undefined, intervalMinutes: number): string {
  const resolved = { ...DEFAULT_SCHEDULE, ...(schedule ?? {}) }
  if (resolved.mode === 'interval') return `Every ${intervalMinutes / 60} h`
  const times = resolved.times.join(', ')
  if (resolved.mode === 'weekly' && resolved.days.length < 7) {
    return `${resolved.days.map((day) => DAYS[day]).join(', ')} at ${times}`
  }
  return `Daily at ${times}`
}

export function PromoWatchModal({
  open,
  onClose,
  watch,
  initial,
}: {
  open: boolean
  onClose: () => void
  watch?: Watch
  initial?: Partial<PromoCriteria>
}) {
  if (!open) return null
  // Remount per watch/open so the form always starts from the right values.
  return <PromoWatchForm key={watch?.id ?? 'new'} onClose={onClose} watch={watch} initial={initial} />
}

function PromoWatchForm({
  onClose,
  watch,
  initial,
}: {
  onClose: () => void
  watch?: Watch
  initial?: Partial<PromoCriteria>
}) {
  const toast = useToast()
  const client = useQueryClient()
  const [criteria, setCriteria] = useState<PromoCriteria>(() => toCriteria(watch?.criteria ?? initial))
  const [name, setName] = useState(watch?.name ?? '')
  // Typed in the display currency; the criteria keep the converted amount.
  const [maxPrice, setMaxPrice] = useState(() => baseToTyped(criteria.max_price_eur))
  const [interval, setIntervalHours] = useState(() =>
    String(Math.max(1, Math.round((watch?.check_interval_minutes ?? 360) / 60))),
  )
  const [draftKeyword, setDraftKeyword] = useState('')

  const patch = (update: Partial<PromoCriteria>) => setCriteria((c) => ({ ...c, ...update }))
  const patchSchedule = (update: Partial<PromoSchedule>) =>
    setCriteria((c) => ({ ...c, schedule: { ...c.schedule, ...update } }))
  const toggle = (list: string[], value: string) =>
    list.includes(value) ? list.filter((v) => v !== value) : [...list, value]

  const addKeyword = (raw: string) => {
    const { keywords, exclude } = splitTerms(raw)
    if (!keywords.length && !exclude.length) return
    patch({ keywords: merge(criteria.keywords, keywords), exclude: merge(criteria.exclude, exclude) })
    setDraftKeyword('')
  }
  const onKeywordKey = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter' || event.key === ',') {
      event.preventDefault()
      addKeyword(draftKeyword)
    } else if (event.key === 'Backspace' && !draftKeyword) {
      if (criteria.exclude.length) patch({ exclude: criteria.exclude.slice(0, -1) })
      else if (criteria.keywords.length) patch({ keywords: criteria.keywords.slice(0, -1) })
    }
  }

  // Include a half-typed keyword so the preview and Save never silently drop it.
  const effective = useMemo<PromoCriteria>(() => {
    const pending = splitTerms(draftKeyword)
    if (!pending.keywords.length && !pending.exclude.length) return criteria
    return {
      ...criteria,
      keywords: merge(criteria.keywords, pending.keywords),
      exclude: merge(criteria.exclude, pending.exclude),
    }
  }, [criteria, draftKeyword])
  const hasTarget = !!(effective.keywords.length || effective.chains.length || effective.categories.length)

  const facets = useQuery({
    queryKey: ['promo-facets', 'watch-form'],
    queryFn: () => api.promotionFacets({}),
    staleTime: 300_000,
  })
  const debounced = useDebounced(effective)
  const preview = useQuery({
    queryKey: ['promo-watch-preview', debounced],
    queryFn: () => api.previewPromotionWatch(debounced),
    enabled: !!(debounced.keywords.length || debounced.chains.length || debounced.categories.length),
    retry: false,
  })

  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: name.trim() || undefined,
        criteria: effective,
        check_interval_minutes: Number(interval) * 60,
      }
      return watch ? api.updateWatch(watch.id, body) : api.createWatch({ type: 'promotion', ...body })
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['watches'] })
      toast(watch ? 'Promotion alert updated' : 'Promotion alert created - see it under Watches')
      onClose()
    },
    onError: (error) =>
      toast(error instanceof ApiError ? readableError(error.message) : 'Could not save the alert', 'error'),
  })

  const schedule = criteria.schedule
  const stores = (facets.data?.stores ?? []).filter((s) => s.has_offers || criteria.chains.includes(s.slug))
  const categories = (facets.data?.categories ?? []).filter((c) => c.key !== 'other')

  return (
    <Modal open onClose={onClose} title={watch ? `Edit “${watch.name}”` : 'New promotion alert'} wide>
      <form
        className="space-y-5"
        onSubmit={(event) => {
          event.preventDefault()
          save.mutate()
        }}
      >
        <Section
          title="What to look for"
          hint="Any of these words or products; a keyword can be several words, e.g. “coffee beans”. Start with − to leave matches out (−decaf), or use quotes for the whole word only (“coffee”)."
        >
          <div className="flex min-h-9.5 flex-wrap items-center gap-1.5 rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface)] px-2 py-1.5 focus-within:border-[var(--accent)]">
            {criteria.keywords.map((keyword) => (
              <span
                key={keyword}
                className="inline-flex items-center gap-1 rounded-full bg-[var(--accent-soft)] py-0.5 pl-2.5 pr-1 text-xs font-medium text-[var(--accent)]"
              >
                {keyword}
                <button
                  type="button"
                  aria-label={`Remove ${keyword}`}
                  onClick={() => patch({ keywords: criteria.keywords.filter((k) => k !== keyword) })}
                  className="grid h-4 w-4 place-items-center rounded-full hover:bg-[var(--accent)]/15"
                >
                  <X size={11} />
                </button>
              </span>
            ))}
            {criteria.exclude.map((word) => (
              <span
                key={`-${word}`}
                className="inline-flex items-center gap-1 rounded-full bg-[var(--bg-subtle)] py-0.5 pl-2.5 pr-1 text-xs font-medium text-[var(--text-muted)] ring-1 ring-[var(--border)]"
                title="Offers with this word are left out"
              >
                <span aria-hidden>−</span>
                <span className="line-through decoration-1">{word}</span>
                <button
                  type="button"
                  aria-label={`Stop excluding ${word}`}
                  onClick={() => patch({ exclude: criteria.exclude.filter((w) => w !== word) })}
                  className="grid h-4 w-4 place-items-center rounded-full hover:bg-[var(--surface-hover)]"
                >
                  <X size={11} />
                </button>
              </span>
            ))}
            <input
              value={draftKeyword}
              onChange={(event) => setDraftKeyword(event.target.value)}
              onKeyDown={onKeywordKey}
              onBlur={() => addKeyword(draftKeyword)}
              placeholder={criteria.keywords.length ? 'Add another…' : 'coffee, nappies, frying pan…'}
              className="h-6 min-w-[8rem] flex-1 bg-transparent px-1 text-sm outline-none placeholder:text-[var(--text-faint)]"
              aria-label="Add keyword"
              autoFocus={!watch}
            />
          </div>
        </Section>

        <Section title="Stores" hint="Leave empty for every store.">
          <div className="flex flex-wrap gap-1.5">
            {stores.map((store) => (
              <Chip
                key={store.slug}
                active={criteria.chains.includes(store.slug)}
                onClick={() => patch({ chains: toggle(criteria.chains, store.slug) })}
              >
                <span
                  className="h-2 w-2 rounded-full ring-1 ring-[var(--border-strong)]"
                  style={{ background: store.color }}
                />
                {store.name}
              </Chip>
            ))}
            {!stores.length && (
              <p className="text-xs faint">Stores appear after the first promotions refresh.</p>
            )}
          </div>
        </Section>

        <Section title="Categories" hint="Leave empty for every category.">
          <div className="flex flex-wrap gap-1.5">
            {categories.map((category) => {
              const Icon = CATEGORY_ICONS[category.key] ?? Package
              return (
                <Chip
                  key={category.key}
                  active={criteria.categories.includes(category.key)}
                  onClick={() => patch({ categories: toggle(criteria.categories, category.key) })}
                >
                  <Icon size={12} /> {category.label}
                </Chip>
              )
            })}
          </div>
        </Section>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1.5">
            <span className="text-sm font-medium">Minimum discount</span>
            <Select
              value={criteria.min_discount ?? ''}
              onChange={(event) =>
                patch({ min_discount: event.target.value ? Number(event.target.value) : null })
              }
            >
              <option value="">Any discount</option>
              <option value="10">10% off or more</option>
              <option value="20">20% off or more</option>
              <option value="30">30% off or more</option>
              <option value="50">50% off or more</option>
            </Select>
          </label>
          <label className="space-y-1.5">
            <span className="text-sm font-medium">Maximum price ({currencySymbol()})</span>
            <Input
              type="number"
              min="0"
              step="0.01"
              value={maxPrice}
              onChange={(event) => {
                setMaxPrice(event.target.value)
                patch({ max_price_eur: typedToBase(event.target.value) ?? null })
              }}
              placeholder="No limit"
            />
          </label>
        </div>

        <Section
          title="When to message me"
          hint="Times use the notification timezone set under Sources. Each check refreshes the stores first if their data is over 3 hours old."
        >
          <SegmentedControl<PromoSchedule['mode']>
            value={schedule.mode}
            onChange={(mode) => patchSchedule({ mode })}
            options={[
              { value: 'daily', label: 'Daily' },
              { value: 'weekly', label: 'Weekly' },
              { value: 'interval', label: 'Every few hours' },
            ]}
          />
          {schedule.mode === 'weekly' && (
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Days">
              {DAYS.map((day, index) => (
                <Chip
                  key={day}
                  active={schedule.days.includes(index)}
                  onClick={() =>
                    patchSchedule({
                      days: schedule.days.includes(index)
                        ? schedule.days.filter((d) => d !== index)
                        : [...schedule.days, index].sort(),
                    })
                  }
                >
                  {day}
                </Chip>
              ))}
            </div>
          )}
          {schedule.mode === 'interval' ? (
            <Select
              value={interval}
              onChange={(event) => setIntervalHours(event.target.value)}
              aria-label="Check every"
              className="max-w-xs"
            >
              {[1, 2, 3, 4, 6, 8, 12, 24].map((h) => (
                <option key={h} value={h}>
                  {h === 1 ? 'Every hour' : `Every ${h} hours`}
                </option>
              ))}
            </Select>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              {schedule.times.map((time, index) => (
                <div key={index} className="flex items-center gap-1">
                  <Clock size={14} className="faint" />
                  <Input
                    type="time"
                    value={time}
                    onChange={(event) =>
                      patchSchedule({
                        times: schedule.times.map((t, i) => (i === index ? event.target.value : t)),
                      })
                    }
                    className="h-8 w-[7.5rem] text-[13px]"
                    aria-label={`Time ${index + 1}`}
                    required
                  />
                  {schedule.times.length > 1 && (
                    <button
                      type="button"
                      onClick={() => patchSchedule({ times: schedule.times.filter((_, i) => i !== index) })}
                      className="grid h-7 w-7 place-items-center rounded faint hover:text-[var(--text)]"
                      aria-label={`Remove time ${time}`}
                    >
                      <X size={13} />
                    </button>
                  )}
                </div>
              ))}
              {schedule.times.length < 6 && (
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => patchSchedule({ times: [...schedule.times, nextTime(schedule.times)] })}
                >
                  <Plus size={13} /> Add time
                </Button>
              )}
            </div>
          )}
          <div className="flex flex-wrap gap-4 pt-1">
            <Checkbox
              checked={criteria.only_new}
              onChange={(only_new) => patch({ only_new })}
              label="Only offers I haven't been sent yet"
            />
            <Checkbox
              checked={criteria.hide_card_only}
              onChange={(hide_card_only) => patch({ hide_card_only })}
              label="Skip card-only prices"
            />
            <Checkbox
              checked={criteria.skip_suspicious}
              onChange={(skip_suspicious) => patch({ skip_suspicious })}
              label="Skip suspicious discounts"
              title="Leave out offers that were cheaper in an earlier promotion, or whose “was” price was raised"
            />
          </div>
        </Section>

        <div className="rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--bg-subtle)] p-3 text-sm">
          {!hasTarget ? (
            <p className="muted">Add a keyword, a store or a category to see what would match.</p>
          ) : preview.isPending ? (
            <p className="muted">Checking current offers…</p>
          ) : preview.error ? (
            <p className="text-[var(--color-up)]">{readableError(preview.error.message)}</p>
          ) : (
            <>
              <p>
                <strong className="tnum">{preview.data?.total ?? 0}</strong> offer
                {preview.data?.total === 1 ? '' : 's'} match right now.{' '}
                <span className="muted">
                  You'll get them in Telegram {scheduleLabel(schedule, Number(interval) * 60).toLowerCase()}
                  {criteria.only_new ? ', then only new ones' : ''}.
                </span>
              </p>
              {!!preview.data?.items.length && (
                <ul className="mt-2 space-y-1">
                  {preview.data.items.slice(0, 4).map((item) => (
                    <li key={item.id} className="flex items-center gap-2 text-xs">
                      <span className="relative h-8 w-8 shrink-0 overflow-hidden rounded bg-[var(--photo-bg)]">
                        {item.image_url && (
                          <img
                            src={item.image_url}
                            alt=""
                            loading="lazy"
                            referrerPolicy="no-referrer"
                            className="absolute inset-0 h-full w-full object-contain"
                          />
                        )}
                      </span>
                      <span className="min-w-0 flex-1 truncate">{item.title}</span>
                      <span className="shrink-0 tnum">{money(item.price_eur)}</span>
                      {item.discount_pct != null && (
                        <span className="shrink-0 font-medium text-[var(--color-down)] tnum">
                          −{Math.round(item.discount_pct)}%
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>

        <TelegramWarning />

        <label className="block space-y-1.5">
          <span className="text-sm font-medium">
            Name <span className="faint">(optional)</span>
          </span>
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder={effective.keywords.join(', ') || 'e.g. Weekly DIY deals'}
            maxLength={256}
          />
        </label>

        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={save.isPending} disabled={!hasTarget}>
            <Send size={14} /> {watch ? 'Save alert' : 'Create alert'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}

function nextTime(times: string[]): string {
  const last = times[times.length - 1] ?? '08:00'
  const hour = (Number(last.slice(0, 2)) + 6) % 24
  return `${String(hour).padStart(2, '0')}:${last.slice(3, 5)}`
}
