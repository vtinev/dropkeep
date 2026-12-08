import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Bell, Flame, Inbox } from 'lucide-react'
import { api } from '@/lib/api'
import type { Deal, Notification, Watch } from '@/lib/api'
import { describeAlert } from '@/lib/alerts'
import { ago, cn, money, num } from '@/lib/format'
import { Link } from '@/lib/router'
import { Skeleton } from '@/components/ui'

/** What the home page shows before a search: what is tracked, the best deals,
 * the latest alerts and the state of each watch. Every figure comes from the API. */
export function HomeOverview() {
  const overview = useQuery({ queryKey: ['overview'], queryFn: api.overview })
  const deals = useQuery({
    queryKey: ['home-deals'],
    queryFn: () => api.deals({ hours: 24 * 7, limit: 6, scope: 'all' }),
  })
  const alerts = useQuery({ queryKey: ['home-alerts'], queryFn: () => api.notifications({ limit: 5 }) })
  const watches = useQuery({ queryKey: ['watches'], queryFn: () => api.watches() })

  return (
    <div className="space-y-6" aria-label="Overview">
      <section aria-label="Tracked so far" className="panels grid-cols-2 lg:grid-cols-4">
        <Figure label="Tracked" value={overview.data && overview.data.offers + overview.data.listings}>
          {overview.data &&
            `${num(overview.data.products)} products, ${num(overview.data.listings)} listings`}
        </Figure>
        <Figure label="New in 24 hours" value={overview.data?.new_last_24h} />
        <Figure label="Prices recorded" value={overview.data?.price_points} />
        <Figure label="Sources on" value={overview.data?.sources_enabled}>
          {overview.data &&
            (overview.data.sources_attention
              ? `${overview.data.sources_attention} need attention`
              : 'All working')}
        </Figure>
      </section>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
        <Block
          title="Best deals this week"
          to="/deals"
          linkLabel="All deals"
          query={deals}
          empty={{
            icon: <Flame size={18} />,
            text: 'Deals appear once prices have some history to compare against.',
          }}
        >
          {(rows: Deal[]) => (
            <table className="w-full table-fixed text-sm">
              <caption className="sr-only">Best deals this week</caption>
              <thead>
                <tr className="text-left text-xs muted">
                  <th className="px-4 py-2 font-medium">Item</th>
                  <th className="hidden w-32 px-4 py-2 text-right font-medium sm:table-cell">Usual</th>
                  <th className="w-44 px-4 py-2 text-right font-medium">Now</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((deal) => (
                  <tr
                    key={`${deal.kind}-${deal.offer_id ?? deal.listing_id}`}
                    className="border-t border-[var(--border)]"
                  >
                    <td className="px-4 py-2.5">
                      {deal.product_id ? (
                        <Link to={`/product/${deal.product_id}`} className="block truncate hover:underline">
                          {deal.title}
                        </Link>
                      ) : (
                        <a
                          href={deal.url}
                          target="_blank"
                          rel="noreferrer"
                          className="block truncate hover:underline"
                        >
                          {deal.title}
                        </a>
                      )}
                      <span className="block truncate text-xs muted">{deal.source_name}</span>
                    </td>
                    <td className="hidden whitespace-nowrap px-4 py-2.5 text-right sm:table-cell">
                      <span className="was">{money(deal.median)}</span>
                    </td>
                    <td className="whitespace-nowrap px-4 py-2.5 text-right">
                      <span className="tnum font-medium">{money(deal.price_eur)}</span>
                      <span className="tnum ml-2 text-xs text-[var(--ok)]">
                        −{Math.round(deal.discount_pct)}%
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Block>

        <Block
          title="Latest alerts"
          to="/notifications"
          linkLabel="Alert inbox"
          query={alerts}
          empty={{ icon: <Inbox size={18} />, text: 'Alerts from your watches land here.' }}
        >
          {(rows: Notification[]) => (
            <ol>
              {rows.map((alert) => {
                const { title, detail, tone } = describeAlert(alert)
                return (
                  <li key={alert.id} className="border-t border-[var(--border)] px-4 py-2.5 first:border-t-0">
                    <div className="flex items-baseline justify-between gap-3">
                      <p
                        className={cn(
                          'min-w-0 truncate text-sm',
                          tone === 'bad' && 'text-[var(--bad)]',
                          tone === 'ok' && alert.event === 'source_health' && 'text-[var(--ok)]',
                        )}
                      >
                        {title}
                      </p>
                      <time className="tnum shrink-0 text-xs text-[var(--cool)]" dateTime={alert.created_at}>
                        {ago(alert.created_at)}
                      </time>
                    </div>
                    {(detail || alert.status === 'failed') && (
                      <p className="mt-0.5 line-clamp-2 text-xs muted">
                        {detail}
                        {alert.status === 'failed' && (
                          <span className="text-[var(--bad)]"> Not delivered.</span>
                        )}
                      </p>
                    )}
                  </li>
                )
              })}
            </ol>
          )}
        </Block>
      </div>

      <Block
        title="Your watches"
        to="/watches"
        linkLabel="Manage watches"
        query={watches}
        empty={{ icon: <Bell size={18} />, text: 'Search for something, then track it to get alerts.' }}
      >
        {(rows: Watch[]) => (
          <table className="w-full table-fixed text-sm">
            <caption className="sr-only">Your watches</caption>
            <thead>
              <tr className="text-left text-xs muted">
                <th className="px-4 py-2 font-medium">Watch</th>
                <th className="hidden w-32 px-4 py-2 font-medium sm:table-cell">Checked</th>
                <th className="w-28 px-4 py-2 font-medium">Last alert</th>
                <th className="w-20 px-4 py-2 text-right font-medium">State</th>
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, 8).map((watch) => (
                <tr key={watch.id} className="border-t border-[var(--border)]">
                  <td className="px-4 py-2.5">
                    <span className="block truncate">{watch.name}</span>
                    <span className="block text-xs muted">{WATCH_TYPES[watch.type] ?? watch.type}</span>
                  </td>
                  <td className="hidden whitespace-nowrap px-4 py-2.5 text-xs sm:table-cell">
                    {watch.last_checked_at ? (
                      <span className="tnum text-[var(--cool)]">{ago(watch.last_checked_at)}</span>
                    ) : (
                      <span className="faint">Not yet</span>
                    )}
                  </td>
                  <td className="whitespace-nowrap px-4 py-2.5 text-xs">
                    {watch.last_triggered_at ? (
                      <span className="tnum muted">{ago(watch.last_triggered_at)}</span>
                    ) : (
                      <span className="faint">None yet</span>
                    )}
                  </td>
                  <td className="whitespace-nowrap px-4 py-2.5 text-right text-xs">
                    {!watch.enabled ? (
                      <span className="muted">Paused</span>
                    ) : watch.muted_until && new Date(watch.muted_until) > new Date() ? (
                      <span className="muted">Muted</span>
                    ) : (
                      <span className="text-[var(--ok)]">On</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Block>
    </div>
  )
}

const WATCH_TYPES: Record<string, string> = {
  product: 'Product',
  search: 'Search',
  real_estate: 'Property',
  promotion: 'Promotion',
}

function Figure({ label, value, children }: { label: string; value?: number; children?: ReactNode }) {
  return (
    <div className="px-4 py-3">
      <p className="text-[13px] font-medium muted">{label}</p>
      {value == null ? (
        <Skeleton className="mt-2 h-7 w-20" />
      ) : (
        <p className="tnum mt-1 text-[1.75rem] leading-tight">{num(value)}</p>
      )}
      {children && <p className="mt-0.5 text-xs muted">{children}</p>}
    </div>
  )
}

type BlockQuery<T> = { data?: T[]; isPending: boolean; error: unknown; refetch: () => unknown }

function Block<T>({
  title,
  to,
  linkLabel,
  query,
  empty,
  children,
}: {
  title: string
  to: string
  linkLabel: string
  query: BlockQuery<T>
  empty: { icon: ReactNode; text: string }
  children: (rows: T[]) => ReactNode
}) {
  return (
    <section className="surface overflow-hidden" aria-label={title}>
      <header className="flex items-center justify-between gap-3 border-b border-[var(--border)] px-4 py-3">
        <h2 className="text-base">{title}</h2>
        <Link
          to={to}
          className="text-[13px] muted underline-offset-4 hover:text-[var(--accent)] hover:underline"
        >
          {linkLabel}
        </Link>
      </header>
      {query.isPending ? (
        <div className="space-y-3 p-4">
          {[0, 1, 2].map((n) => (
            <Skeleton key={n} className="h-9 w-full" />
          ))}
        </div>
      ) : query.error ? (
        <div className="flex items-center justify-between gap-3 p-4 text-sm">
          <span className="text-[var(--bad)]">Could not load this.</span>
          <button
            type="button"
            onClick={() => void query.refetch()}
            className="muted underline underline-offset-4 hover:text-[var(--text)]"
          >
            Try again
          </button>
        </div>
      ) : !query.data?.length ? (
        <div className="flex items-center gap-3 p-4 text-sm muted">
          <span className="faint">{empty.icon}</span>
          {empty.text}
        </div>
      ) : (
        children(query.data)
      )}
    </section>
  )
}
