import { ExternalLink, EyeOff, ImageOff, MapPin, Plus } from 'lucide-react'
import { useState } from 'react'
import type { SearchResult } from '@/lib/api'
import { ago, CONDITION_LABELS, currencyCode, money, num, publishedLabel } from '@/lib/format'
import { Badge, Button } from '@/components/ui'
import { Link } from '@/lib/router'
import { AddToListButton } from '@/components/AddToList'

function Thumb({ src, alt }: { src: string | null; alt: string }) {
  const [loaded, setLoaded] = useState(false)
  const [failed, setFailed] = useState(false)
  // Older stored results can still contain a shop's loading placeholder.
  const hasImage = src && !/\/loading\d*\.gif(?:\?|$)/i.test(src) && !failed
  return (
    <div className="relative aspect-square w-full shrink-0 overflow-hidden rounded-[var(--radius-control)] bg-[var(--bg-subtle)]">
      {hasImage ? (
        <>
          {!loaded && (
            <div role="status" className="product-image-loading absolute inset-0 grid place-items-center">
              <span aria-hidden="true" className="product-image-loader">
                <i />
                <i />
                <i />
              </span>
              <span className="sr-only">Loading image</span>
            </div>
          )}
          <img
            src={src}
            alt={alt}
            loading="lazy"
            className={`absolute inset-0 h-full w-full object-contain transition-[opacity,transform] duration-300 motion-safe:group-hover:scale-[1.02] motion-reduce:transition-none ${loaded ? 'opacity-100' : 'opacity-0'}`}
            onLoad={() => setLoaded(true)}
            onError={() => setFailed(true)}
          />
        </>
      ) : (
        <div className="grid h-full place-items-center faint">
          <ImageOff size={24} strokeWidth={1.25} aria-hidden="true" />
          <span className="sr-only">Image unavailable</span>
        </div>
      )}
    </div>
  )
}

const sentence = (text: string, first: boolean) =>
  first ? text.charAt(0).toUpperCase() + text.slice(1) : text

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
  const published = publishedLabel(result.posted_at)
  return (
    <article className="surface comparison-row group transition-colors hover:border-[var(--border-strong)]">
      <div className="relative min-w-0">
        <a
          href={result.url}
          target="_blank"
          rel="noreferrer noopener"
          aria-label={`Open listing image for ${result.title}`}
        >
          <Thumb key={result.image_url} src={result.image_url} alt={result.title} />
        </a>
      </div>

      <div className="flex min-w-0 flex-col gap-1.5">
        <div className="order-1 flex flex-wrap items-center gap-1.5">
          <Badge tone="neutral">{result.source_name}</Badge>
          {condition && <Badge tone={result.condition === 'new' ? 'accent' : 'neutral'}>{condition}</Badge>}
        </div>

        <a
          href={result.url}
          target="_blank"
          rel="noreferrer noopener"
          className="break-words text-sm font-medium leading-snug hover:text-[var(--accent)]"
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
          {published && (
            <time dateTime={result.posted_at!} className="text-[var(--text-muted)]">
              {published},{' '}
            </time>
          )}
          {sentence(
            result.last_seen_at ? `checked ${ago(result.last_seen_at)}` : 'check time unavailable',
            !published,
          )}
          {result.kind === 'offer' && result.shipping_eur == null ? ', shipping unknown' : ''}
          {result.source_attention ? ', source needs attention' : ''}
        </p>
      </div>
      <div className="col-span-2 flex min-w-0 flex-wrap items-center justify-between gap-2 border-t pt-2 md:col-span-1 md:flex-col md:items-end md:border-t-0 md:pt-0 md:text-right">
        <div>
          <p className="text-lg font-semibold tnum leading-none">{money(result.price_eur)}</p>
          {result.currency !== currencyCode() && result.price !== null && (
            <p className="mt-1 text-xs faint tnum">
              {num(result.price, 2)} {result.currency}
            </p>
          )}
        </div>
        <div className="flex flex-wrap gap-1">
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
            className="min-h-11 min-w-11 md:min-h-8 md:min-w-8"
          />
          {result.product_id && (
            <Link
              to={`/product/${result.product_id}`}
              className="grid h-11 w-11 place-items-center md:h-8 md:w-8 rounded-[var(--radius-control)] border border-[var(--border)] transition-colors hover:bg-[var(--surface-hover)]"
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
              className="min-h-11 md:min-h-8"
            >
              <Plus size={13} /> {trackLabel}
            </Button>
          )}
        </div>
      </div>
    </article>
  )
}

export function CardSkeleton() {
  return (
    <div className="surface comparison-row" aria-hidden="true">
      <div className="skeleton aspect-square" />
      <div className="min-w-0 space-y-2">
        <div className="skeleton h-4 w-full max-w-80" />
        <div className="skeleton h-3 w-2/3 max-w-48" />
      </div>
      <div className="col-span-2 flex justify-between gap-2 md:col-span-1 md:flex-col md:items-end">
        <div className="skeleton h-6 w-20" />
        <div className="skeleton h-8 w-28" />
      </div>
    </div>
  )
}
