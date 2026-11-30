import { ExternalLink, EyeOff, ImageOff, MapPin, Plus } from 'lucide-react'
import { useState } from 'react'
import type { SearchResult } from '@/lib/api'
import { ago, CONDITION_LABELS, money, num } from '@/lib/format'
import { Badge, Button } from '@/components/ui'
import { Link } from '@/lib/router'
import { AddToListButton } from '@/components/AddToList'

function Thumb({ src, alt }: { src: string | null; alt: string }) {
  const [loaded, setLoaded] = useState(false)
  const [failed, setFailed] = useState(false)
  // Older stored results can still contain a shop's loading placeholder.
  const hasImage = src && !/\/loading\d*\.gif(?:\?|$)/i.test(src) && !failed
  return (
    <div className="relative aspect-square w-full shrink-0 overflow-hidden rounded-t-[var(--radius-card)] bg-[var(--bg-subtle)]">
      {hasImage ? (
        <>
          {!loaded && (
            <div
              role="status"
              className="product-image-loading absolute inset-0 flex flex-col items-center justify-center gap-3"
            >
              <span aria-hidden="true" className="product-image-loader">
                <i />
                <i />
                <i />
              </span>
              <span className="text-[11px] tracking-wide muted">Loading image</span>
            </div>
          )}
          <img
            src={src}
            alt={alt}
            loading="lazy"
            className={`absolute inset-0 h-full w-full object-contain transition-[opacity,transform] duration-300 group-hover:scale-[1.03] ${loaded ? 'opacity-100' : 'opacity-0'}`}
            onLoad={() => setLoaded(true)}
            onError={() => setFailed(true)}
          />
        </>
      ) : (
        <div className="flex h-full flex-col items-center justify-center gap-3 faint">
          <ImageOff size={24} strokeWidth={1.25} aria-hidden="true" />
          <span className="text-[11px]">Image unavailable</span>
        </div>
      )}
    </div>
  )
}

export function ResultCard({
  result,
  onTrack,
  tracking,
  trackLabel = 'Track search',
  onHideSeller,
}: {
  result: SearchResult
  onTrack?: (result: SearchResult) => void
  tracking?: boolean
  trackLabel?: string
  onHideSeller?: (seller: string) => void
}) {
  const condition = CONDITION_LABELS[result.condition]
  return (
    <article className="surface group flex flex-col overflow-hidden transition-shadow hover:shadow-[var(--shadow-pop)]">
      <div className="relative">
        <a href={result.url} target="_blank" rel="noreferrer noopener">
          <Thumb key={result.image_url} src={result.image_url} alt={result.title} />
        </a>
        <AddToListButton
          target={
            result.id != null
              ? { kind: result.kind, ref_id: result.id, title: result.title }
              : {
                  kind: 'custom',
                  title: result.title,
                  url: result.url,
                  store: result.source_name,
                  price_eur: result.price_eur,
                  image_url: result.image_url,
                }
          }
          className="absolute right-2 top-2"
        />
      </div>

      <div className="flex flex-1 flex-col gap-2 p-3.5">
        <div className="flex items-start justify-between gap-2">
          <Badge tone="neutral">{result.source_name}</Badge>
          {condition && <Badge tone={result.condition === 'new' ? 'accent' : 'neutral'}>{condition}</Badge>}
        </div>

        <a
          href={result.url}
          target="_blank"
          rel="noreferrer noopener"
          className="line-clamp-2 text-sm font-medium leading-snug hover:text-[var(--accent)]"
          title={result.title}
        >
          {result.title}
        </a>

        {result.location && (
          <p className="flex items-center gap-1 text-xs faint">
            <MapPin size={11} />
            <span className="truncate">{result.location}</span>
          </p>
        )}
        {result.seller && (
          <div className="flex items-center justify-between gap-2 text-xs faint">
            <span className="truncate">Seller: {result.seller}</span>
            {onHideSeller && (
              <button
                type="button"
                className="flex shrink-0 items-center gap-1 hover:text-[var(--text)]"
                onClick={() => onHideSeller(result.seller!)}
              >
                <EyeOff size={11} /> Hide
              </button>
            )}
          </div>
        )}

        <p className="text-xs faint">
          {result.last_seen_at ? `Checked ${ago(result.last_seen_at)}` : 'Check time unavailable'}
          {result.kind === 'offer' && result.shipping_eur == null ? ' · Shipping unknown' : ''}
          {result.source_attention ? ' · Source needs attention' : ''}
        </p>
        <div className="mt-auto flex items-end justify-between gap-2 pt-1">
          <div>
            <p className="text-lg font-semibold tnum leading-none">{money(result.price_eur)}</p>
            {result.currency !== 'EUR' && result.price !== null && (
              <p className="mt-1 text-xs faint tnum">
                {num(result.price, 2)} {result.currency}
              </p>
            )}
          </div>
          <div className="flex gap-1">
            {result.product_id && (
              <Link
                to={`/product/${result.product_id}`}
                className="grid h-8 w-8 place-items-center rounded-[var(--radius-control)] border border-[var(--border)] transition-colors hover:bg-[var(--surface-hover)]"
                aria-label="Price history"
              >
                <ExternalLink size={14} />
              </Link>
            )}
            {onTrack && (
              <Button
                size="sm"
                variant="primary"
                loading={tracking}
                onClick={() => onTrack(result)}
                className="h-8"
              >
                <Plus size={13} /> {trackLabel}
              </Button>
            )}
          </div>
        </div>
      </div>
    </article>
  )
}

export function CardSkeleton() {
  return (
    <div className="surface overflow-hidden">
      <div className="skeleton aspect-square w-full rounded-none" />
      <div className="space-y-2 p-3.5">
        <div className="skeleton h-3 w-20" />
        <div className="skeleton h-4 w-full" />
        <div className="skeleton h-4 w-2/3" />
        <div className="skeleton h-6 w-24" />
      </div>
    </div>
  )
}
