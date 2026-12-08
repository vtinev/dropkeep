import { useState } from 'react'
import { Bell, BellOff, Flame } from 'lucide-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { PageHeader } from '@/components/Layout'
import {
  Badge,
  Button,
  EmptyState,
  ErrorNote,
  SegmentedControl,
  Select,
  Skeleton,
  useToast,
} from '@/components/ui'
import { api } from '@/lib/api'
import { money } from '@/lib/format'
import { AddToListButton } from '@/components/AddToList'

type Scope = 'interests' | 'all'

export function DealsPage() {
  const [hours, setHours] = useState('168')
  const [scope, setScope] = useState<Scope>('interests')
  const deals = useQuery({
    queryKey: ['deals', hours, scope],
    queryFn: () => api.deals({ hours: Number(hours), limit: 40, scope }),
  })
  return (
    <>
      <PageHeader
        title="Deals"
        description="Products and listings priced well below their own history or comparable market prices."
        actions={
          <>
            <Select
              value={hours}
              onChange={(event) => setHours(event.target.value)}
              aria-label="Deal time window"
            >
              <option value="24">Last 24 hours</option>
              <option value="168">Last 7 days</option>
              <option value="720">Last 30 days</option>
            </Select>
            <DealAlertsButton />
          </>
        }
      />
      <DealAlertsStrip />
      <div className="mb-4">
        <SegmentedControl<Scope>
          value={scope}
          onChange={setScope}
          options={[
            { value: 'interests', label: 'Things I watch' },
            { value: 'all', label: 'Everything' },
          ]}
        />
      </div>
      {deals.error && <ErrorNote error={deals.error} />}
      {deals.isPending && (
        <div className="grid gap-2">
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} className="h-14" />
          ))}
        </div>
      )}
      {!deals.isPending &&
        !deals.data?.length &&
        (scope === 'interests' ? (
          <EmptyState
            icon={<Flame size={24} />}
            title="No deals on things you watch"
            description="This view shows deals that match your watches or shopping lists. Add a watch, or look at every deal."
            action={<Button onClick={() => setScope('all')}>Show every deal</Button>}
          />
        ) : (
          <EmptyState
            icon={<Flame size={24} />}
            title="No strong deals yet"
            description="Deals appear after enough comparable prices or product history has accumulated."
          />
        ))}
      {!!deals.data?.length && (
        <ol
          className="surface divide-y divide-[var(--border)] overflow-hidden"
          aria-label="Deals, best first"
        >
          <li
            aria-hidden
            className="hidden grid-cols-[2rem_minmax(0,1fr)_7.5rem_10rem_2.75rem] gap-x-4 px-4 py-2 text-xs muted sm:grid"
          >
            <span />
            <span>Item</span>
            <span className="text-right">Usual</span>
            <span className="text-right">Now</span>
            <span />
          </li>
          {deals.data.map((deal, index) => {
            const refId = deal.kind === 'offer' ? deal.offer_id : deal.listing_id
            return (
              <li
                key={`${deal.kind}-${deal.listing_id ?? deal.offer_id}`}
                className="grid grid-cols-[2rem_minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 px-4 py-3 transition-colors hover:bg-[var(--surface-hover)] sm:grid-cols-[2rem_minmax(0,1fr)_7.5rem_10rem_2.75rem]"
              >
                <span className="tnum text-sm faint">{index + 1}</span>
                <a href={deal.url} target="_blank" rel="noreferrer" className="min-w-0">
                  <span className="line-clamp-2 text-sm font-medium hover:underline">{deal.title}</span>
                  <span className="block text-xs muted">
                    {[
                      deal.kind === 'offer' ? 'Below its price history' : 'Below comparable listings',
                      deal.source_name,
                      deal.sample
                        ? `${deal.sample} ${deal.kind === 'offer' ? 'observations' : 'comparables'}`
                        : null,
                    ]
                      .filter(Boolean)
                      .join(', ')}
                  </span>
                </a>
                <span className="was hidden text-right text-sm sm:block">{money(deal.median)}</span>
                <span className="col-start-2 flex items-baseline gap-2 sm:col-start-auto sm:justify-end">
                  <strong className="tnum font-medium">{money(deal.price_eur)}</strong>
                  <Badge tone="down">−{Math.round(deal.discount_pct)}%</Badge>
                </span>
                <span className="row-span-2 row-start-1 col-start-3 self-center sm:row-span-1 sm:col-start-auto">
                  {refId != null && (
                    <AddToListButton target={{ kind: deal.kind, ref_id: refId, title: deal.title }} />
                  )}
                </span>
              </li>
            )
          })}
        </ol>
      )}
    </>
  )
}

function useDealSettings() {
  const client = useQueryClient()
  const toast = useToast()
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const update = useMutation({
    mutationFn: (values: Record<string, unknown>) => api.updateSettings(values),
    onSuccess: (data) => client.setQueryData(['settings'], data),
    onError: (error) => toast(error.message, 'error'),
  })
  const data = settings.data ?? {}
  return {
    loaded: !!settings.data,
    enabled: data.deal_alerts_enabled !== false,
    scope: (data.deal_alerts_scope as Scope | undefined) ?? 'interests',
    minDiscount: Number(data.deal_min_discount_pct ?? 20),
    time: `${String(data.digest_hour ?? 8).padStart(2, '0')}:${String(data.digest_minute ?? 0).padStart(2, '0')}`,
    update,
    toast,
  }
}

function DealAlertsButton() {
  const { loaded, enabled, update, toast } = useDealSettings()
  if (!loaded) return null
  return (
    <Button
      variant={enabled ? 'secondary' : 'primary'}
      loading={update.isPending}
      onClick={() =>
        update.mutate(
          { deal_alerts_enabled: !enabled },
          { onSuccess: () => toast(enabled ? 'Deal alerts turned off' : 'Deal alerts turned on') },
        )
      }
      aria-pressed={enabled}
    >
      {enabled ? (
        <>
          <BellOff size={15} /> Turn off deal alerts
        </>
      ) : (
        <>
          <Bell size={15} /> Turn on deal alerts
        </>
      )}
    </Button>
  )
}

const DISCOUNTS = [15, 20, 30, 40, 50]

function DealAlertsStrip() {
  const { loaded, enabled, scope, minDiscount, time, update } = useDealSettings()
  if (!loaded) return null
  return (
    <section
      className="surface mb-4 flex flex-wrap items-center gap-x-2 gap-y-2 p-3 text-sm"
      aria-label="Deal alerts"
    >
      {enabled ? (
        <Bell size={15} className="shrink-0 text-[var(--accent)]" />
      ) : (
        <BellOff size={15} className="shrink-0 faint" />
      )}
      {enabled ? (
        <>
          <span>Your {time} Telegram digest includes</span>
          <Select
            className="h-8 w-auto text-[13px]"
            value={scope}
            onChange={(event) => update.mutate({ deal_alerts_scope: event.target.value })}
            aria-label="Which deals to include"
          >
            <option value="interests">deals on things I watch</option>
            <option value="all">every deal</option>
          </Select>
          <span>at least</span>
          <Select
            className="h-8 w-auto text-[13px]"
            value={String(minDiscount)}
            onChange={(event) => update.mutate({ deal_min_discount_pct: Number(event.target.value) })}
            aria-label="Minimum discount"
          >
            {DISCOUNTS.map((pct) => (
              <option key={pct} value={pct}>
                {pct}%
              </option>
            ))}
            {!DISCOUNTS.includes(minDiscount) && <option value={minDiscount}>{minDiscount}%</option>}
          </Select>
          <span>below the usual price.</span>
        </>
      ) : (
        <span className="muted">
          Deal alerts are off, so the daily digest leaves deals out. Your watch alerts are not affected.
        </span>
      )}
    </section>
  )
}
