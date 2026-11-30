import { useState } from 'react'
import type { ReactNode } from 'react'
import { BookOpen, FileText } from 'lucide-react'
import { EmptyState, ErrorNote } from '@/components/ui'
import type { Brochure, PromoStore } from '@/lib/api'
import { cn } from '@/lib/format'
import { dateRange } from '@/lib/promoDates'
import { StoreDot, GridSkeleton } from '@/components/promotions/PromoCard'

export function BrochureSection({
  brochures,
  pending,
  error,
  storeMap,
  emptyAction,
}: {
  brochures?: Brochure[]
  pending: boolean
  error: unknown
  storeMap: Record<string, PromoStore>
  emptyAction?: ReactNode
}) {
  const current = brochures?.filter((b) => !b.upcoming) ?? []
  const upcoming = brochures?.filter((b) => b.upcoming) ?? []
  return (
    <section className="mt-5" aria-label="Brochures">
      {!!error && <ErrorNote error={error} />}
      {pending && <GridSkeleton />}
      {!pending && !brochures?.length && (
        <EmptyState
          icon={<BookOpen size={24} />}
          title="No brochures yet"
          description="Weekly leaflets appear here after the stores are checked."
          action={emptyAction}
        />
      )}
      {[
        { title: 'Current', list: current },
        { title: 'Coming soon', list: upcoming },
      ]
        .filter((group) => group.list.length)
        .map((group) => (
          <div key={group.title} className="mb-8">
            <h2 className="mb-3 text-sm font-semibold">
              {group.title} <span className="font-normal faint tnum">{group.list.length}</span>
            </h2>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6">
              {group.list.map((brochure) => (
                <BrochureCard key={brochure.id} brochure={brochure} store={storeMap[brochure.chain]} />
              ))}
            </div>
          </div>
        ))}
    </section>
  )
}

export function BrochureCard({ brochure, store }: { brochure: Brochure; store?: PromoStore }) {
  const [broken, setBroken] = useState(false)
  return (
    <div className="surface group flex flex-col overflow-hidden transition-colors hover:border-[var(--border-strong)]">
      <a
        href={brochure.url}
        target="_blank"
        rel="noreferrer"
        className="relative block aspect-[3/4] w-full shrink-0 overflow-hidden bg-[var(--bg-subtle)]"
        aria-label={`Open ${brochure.chain_name} brochure`}
      >
        {brochure.cover_url && !broken ? (
          <img
            src={brochure.cover_url}
            alt=""
            loading="lazy"
            decoding="async"
            referrerPolicy="no-referrer"
            onError={() => setBroken(true)}
            className="absolute inset-0 h-full w-full object-cover object-top"
          />
        ) : (
          <div className="grid h-full place-items-center p-4 text-center">
            <div>
              <StoreDot store={store} className="mx-auto mb-2 h-6 w-6" />
              <p className="text-sm font-semibold">{brochure.chain_name}</p>
            </div>
          </div>
        )}
      </a>
      <div className="flex flex-1 flex-col p-3">
        <p className="flex items-center gap-1.5 text-xs muted">
          <StoreDot store={store} className="h-2 w-2" /> {brochure.chain_name}
        </p>
        <a
          href={brochure.url}
          target="_blank"
          rel="noreferrer"
          className="mt-1 line-clamp-2 text-sm font-medium leading-snug hover:underline"
          title={brochure.title}
        >
          {brochure.title}
        </a>
        <p
          className={cn(
            'mt-auto pt-2 text-xs',
            brochure.upcoming ? 'font-medium text-[var(--accent)]' : 'faint',
          )}
        >
          {dateRange(brochure.valid_from, brochure.valid_to)}
          {brochure.page_count ? ` · ${brochure.page_count} pages` : ''}
        </p>
        {brochure.pdf_url && brochure.pdf_url !== brochure.url && (
          <a
            href={brochure.pdf_url}
            target="_blank"
            rel="noreferrer"
            className="mt-1 inline-flex items-center gap-1 text-xs text-[var(--accent)] hover:underline"
          >
            <FileText size={12} /> PDF
          </a>
        )}
      </div>
    </div>
  )
}
