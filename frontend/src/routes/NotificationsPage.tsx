import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Inbox, RotateCcw } from 'lucide-react'
import { PageHeader } from '@/components/Layout'
import { Badge, Button, EmptyState, ErrorNote, Select, Skeleton, useToast } from '@/components/ui'
import { api } from '@/lib/api'
import { describeAlert } from '@/lib/alerts'
import { ago, cn, money } from '@/lib/format'
import { Link } from '@/lib/router'

export function NotificationsPage() {
  const [status, setStatus] = useState('')
  const [offset, setOffset] = useState(0)
  const client = useQueryClient()
  const toast = useToast()
  const notifications = useQuery({
    queryKey: ['notifications', status, offset],
    queryFn: () => api.notifications({ status, offset, limit: 50 }),
    refetchInterval: 30_000,
  })
  const retry = useMutation({
    mutationFn: api.retryNotification,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['notifications'] })
      toast('Alert queued for another delivery attempt')
    },
    onError: (error) => toast(error.message, 'error'),
  })
  const retryPush = useMutation({
    mutationFn: api.retryPushDelivery,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['notifications'] })
      toast('Browser alert queued for retry')
    },
    onError: (error) => toast(error.message, 'error'),
  })
  return (
    <>
      <PageHeader
        title="Alert inbox"
        description="Review what matched, why it matched, and delivery to Telegram and subscribed browsers."
        actions={
          <Select
            aria-label="Delivery status"
            value={status}
            onChange={(event) => {
              setStatus(event.target.value)
              setOffset(0)
            }}
          >
            <option value="">All delivery states</option>
            {['pending', 'sent', 'failed', 'suppressed'].map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </Select>
        }
      />
      {notifications.error && <ErrorNote error={notifications.error} />}
      {notifications.isPending && <Skeleton className="h-48" />}
      {notifications.data?.length === 0 && (
        <EmptyState
          icon={<Inbox size={24} />}
          title="No alerts here"
          description="Matching watches and source health updates will appear here."
        />
      )}
      <div
        className={cn(
          !!notifications.data?.length && 'surface divide-y divide-[var(--border)] overflow-hidden',
        )}
      >
        {notifications.data?.map((notification) => {
          const payload = notification.payload
          const reason = payload.reason as Record<string, unknown> | undefined
          const described = describeAlert(notification)
          return (
            <article
              key={notification.id}
              className="grid gap-x-6 gap-y-2 px-4 py-3.5 sm:grid-cols-[8.5rem_minmax(0,1fr)]"
            >
              <div className="flex flex-wrap items-center gap-2 sm:flex-col sm:items-start sm:gap-1">
                <time className="tnum text-xs text-[var(--cool)]" dateTime={notification.created_at}>
                  {ago(notification.created_at)}
                </time>
                <div className="flex items-center gap-2">
                  <Badge
                    tone={
                      notification.status === 'failed'
                        ? 'warn'
                        : notification.status === 'sent'
                          ? 'down'
                          : 'neutral'
                    }
                  >
                    {notification.status}
                  </Badge>
                  <span className="text-xs muted">{notification.event.replaceAll('_', ' ')}</span>
                </div>
                <span className="text-xs faint">
                  {notification.channel}, {notification.attempts}{' '}
                  {notification.attempts === 1 ? 'attempt' : 'attempts'}
                </span>
              </div>
              <div className="min-w-0">
                <h2
                  className={cn(
                    'text-[15px] font-medium tracking-normal',
                    described.tone === 'bad' && 'text-[var(--bad)]',
                  )}
                >
                  {described.title}
                </h2>
                {(notification.event === 'source_health' || notification.event === 'promotions') &&
                  described.detail && <p className="mt-0.5 text-sm muted">{described.detail}</p>}
                {payload.watch_name != null && (
                  <p className="mt-1 text-sm muted">Watch: {String(payload.watch_name)}</p>
                )}
                {payload.price_eur != null && (
                  <p className="mt-1.5 tnum">
                    {payload.old_price_eur != null && (
                      <span className="was mr-2">{money(Number(payload.old_price_eur))}</span>
                    )}
                    <span className="font-medium">{money(Number(payload.price_eur))}</span>
                    {payload.drop_pct != null && (
                      <span className="ml-2 text-sm text-[var(--ok)]">{Number(payload.drop_pct)}% drop</span>
                    )}
                  </p>
                )}
                {reason && (
                  <div className="mt-3 text-sm muted">
                    <p>
                      {reason.type === 'product'
                        ? reason.notify_on === 'restock'
                          ? 'An offer came back in stock'
                          : reason.notify_on === 'below_target'
                            ? `Price reached the target of ${money(Number(reason.target_price_eur))}`
                            : `Price dropped by at least ${Number(reason.drop_threshold_pct)}%`
                        : reason.query
                          ? `Matched search: ${String(reason.query)}`
                          : reason.type === 'promotion'
                            ? 'Matched saved promotion criteria'
                            : 'Matched saved property criteria'}
                    </p>
                    {reason.criteria && Object.keys(reason.criteria).length > 0 ? (
                      <details className="mt-2">
                        <summary className="cursor-pointer">Matching criteria</summary>
                        <pre className="mt-2 overflow-x-auto whitespace-pre-wrap break-words text-xs">
                          {JSON.stringify(reason.criteria, null, 2)}
                        </pre>
                      </details>
                    ) : null}
                  </div>
                )}
                {notification.error && (
                  <p role="alert" className="mt-2 text-sm text-[var(--bad)]">
                    Delivery failed: {notification.error}
                  </p>
                )}
                {notification.push_deliveries?.map((delivery) => (
                  <div key={delivery.id} className="mt-3 flex flex-wrap items-center gap-2 text-xs muted">
                    <Badge>
                      Browser {delivery.subscription_id}: {delivery.status}
                    </Badge>
                    <span>
                      {delivery.attempts} attempts{delivery.error ? `, ${delivery.error}` : ''}
                    </span>
                    {delivery.status === 'failed' && (
                      <Button
                        size="sm"
                        loading={retryPush.isPending && retryPush.variables === delivery.id}
                        onClick={() => retryPush.mutate(delivery.id)}
                      >
                        Retry browser alert
                      </Button>
                    )}
                  </div>
                ))}
                <div className="mt-2 flex flex-wrap items-center gap-3">
                  {typeof payload.url === 'string' && /^https?:\/\//.test(payload.url) && (
                    <a href={payload.url} target="_blank" rel="noreferrer" className="text-sm underline">
                      Open source
                    </a>
                  )}
                  {notification.watch_id && (
                    <Link to="/watches" className="text-sm underline">
                      Manage watches
                    </Link>
                  )}
                  {notification.status === 'failed' && (
                    <Button
                      size="sm"
                      loading={retry.isPending && retry.variables === notification.id}
                      onClick={() => retry.mutate(notification.id)}
                    >
                      <RotateCcw size={14} /> Retry delivery
                    </Button>
                  )}
                </div>
              </div>
            </article>
          )
        })}
      </div>
      <div className="mt-5 flex justify-end gap-2">
        <Button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 50))}>
          Previous
        </Button>
        <Button disabled={(notifications.data?.length ?? 0) < 50} onClick={() => setOffset(offset + 50)}>
          Next
        </Button>
      </div>
    </>
  )
}
