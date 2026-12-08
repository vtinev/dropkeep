import { memo, useState } from 'react'
import { CircleAlert, CreditCard, Package, Repeat, TrendingDown } from 'lucide-react'
import { CATEGORY_ICONS } from '@/components/PromoWatchModal'
import { Skeleton } from '@/components/ui'
import type { PriceInsight, PromoStore, Promotion } from '@/lib/api'
import { AddToListButton } from '@/components/AddToList'
import { cn, money } from '@/lib/format'
import { validity } from '@/lib/promoDates'

const INSIGHT_STYLE: Record<PriceInsight['kind'], { icon: typeof Repeat; className: string; hint: string }> =
  {
    best: {
      icon: TrendingDown,
      className: 'font-medium text-down',
      hint: 'Cheaper than any earlier promotion of this product at this store.',
    },
    same: {
      icon: Repeat,
      className: 'faint',
      hint: 'This store has offered the same price before; it comes around regularly.',
    },
    worse: {
      icon: CircleAlert,
      className: 'font-medium text-[var(--warn)]',
      hint: 'This store sold it cheaper in an earlier promotion.',
    },
    inflated: {
      icon: CircleAlert,
      className: 'font-medium text-[var(--warn)]',
      hint: 'The “was” price is higher than in earlier promotions, so the discount looks bigger than it is.',
    },
  }

export function InsightNote({ insight }: { insight: PriceInsight }) {
  const style = INSIGHT_STYLE[insight.kind]
  const Icon = style.icon
  return (
    <p className={cn('mt-1 flex items-start gap-1 text-xs leading-snug', style.className)} title={style.hint}>
      <Icon size={12} className="mt-px shrink-0" aria-hidden />
      <span>{insight.label}</span>
    </p>
  )
}

export const StoreDot = ({ store, className }: { store?: Pick<PromoStore, 'color'>; className?: string }) => (
  <span
    aria-hidden
    className={cn(
      'inline-block h-2.5 w-2.5 shrink-0 rounded-full ring-1 ring-[var(--border-strong)]',
      className,
    )}
    style={{ background: store?.color ?? 'var(--border-strong)' }}
  />
)

export const PromoCard = memo(function PromoCard({ item, store }: { item: Promotion; store?: PromoStore }) {
  const [broken, setBroken] = useState(false)
  const Icon = CATEGORY_ICONS[item.category] ?? Package
  const when = validity(item.valid_from, item.valid_to)
  const body = (
    <>
      <div className="relative aspect-square w-full shrink-0 overflow-hidden bg-[var(--photo-bg)]">
        {item.image_url && !broken ? (
          <img
            src={item.image_url}
            alt=""
            loading="lazy"
            decoding="async"
            referrerPolicy="no-referrer"
            onError={() => setBroken(true)}
            className="absolute inset-0 h-full w-full object-contain p-3"
          />
        ) : (
          <div className="absolute inset-0 grid place-items-center bg-[var(--bg-subtle)] faint">
            <Icon size={28} />
          </div>
        )}
        {item.discount_pct != null && item.discount_pct >= 1 && (
          <span className="absolute left-2 top-2 rounded-md bg-[var(--ok)] px-1.5 py-0.5 text-xs font-medium text-[var(--surface)] tnum">
            −{Math.round(item.discount_pct)}%
          </span>
        )}
        {item.loyalty && (
          <span className="absolute bottom-2 left-2 inline-flex items-center gap-1 rounded-md bg-[var(--scrim)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--on-scrim)]">
            <CreditCard size={11} /> {item.loyalty}
          </span>
        )}
      </div>
      <div className="flex flex-1 flex-col p-3">
        <p className="flex items-center gap-1.5 text-xs muted">
          <StoreDot store={store} className="h-2 w-2" />
          {item.chain_name}
        </p>
        <p className="mt-1 line-clamp-2 min-h-[2.5rem] text-sm font-medium leading-snug" title={item.title}>
          {item.title}
        </p>
        <div className="mt-auto flex flex-wrap items-baseline gap-x-2 pt-2">
          {item.price_eur != null ? (
            <strong className="text-lg tracking-tight tnum">{money(item.price_eur)}</strong>
          ) : (
            <span className="text-xs muted">Price in brochure</span>
          )}
          {item.old_price_eur != null && <s className="text-xs faint tnum">{money(item.old_price_eur)}</s>}
          {item.unit && <span className="text-xs faint">{item.unit}</span>}
        </div>
        {item.insight && <InsightNote insight={item.insight} />}
        {when && (
          <p
            className={cn(
              'mt-1 text-xs',
              when.tone === 'warn' && 'font-medium text-[var(--warn)]',
              when.tone === 'accent' && 'font-medium text-[var(--accent)]',
              when.tone === 'plain' && 'faint',
            )}
          >
            {when.text}
          </p>
        )}
      </div>
    </>
  )
  const className =
    'surface group flex flex-1 flex-col overflow-hidden transition-colors hover:border-[var(--border-strong)]'
  return (
    <div className="relative flex">
      {item.url ? (
        <a href={item.url} target="_blank" rel="noreferrer" className={className}>
          {body}
        </a>
      ) : (
        <div className={className}>{body}</div>
      )}
      <AddToListButton
        target={{ kind: 'promotion', ref_id: item.id, title: item.title }}
        className="absolute right-2 top-2"
      />
    </div>
  )
})

export function GridSkeleton() {
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
      {Array.from({ length: 10 }, (_, i) => (
        <Skeleton key={i} className="aspect-[3/4]" />
      ))}
    </div>
  )
}
