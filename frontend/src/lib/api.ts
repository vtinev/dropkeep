/**
 * Typed API client.
 *
 * The token lives in localStorage: this app is meant for a LAN or Tailscale
 * address with a single user, so there is no login flow to speak of - just a
 * token you paste once.
 */

import type {
  ListingMap,
  Deal,
  Product,
  ProductDetail,
  Listing,
  Watch,
  WatchPreview,
  WatchTestResult,
  Source,
  SourceHealth,
  SourceSettings,
  PricePoint,
  ProductHistory,
  Overview,
  Notification,
  TrackUrlResult,
  DistrictStat,
  ShoppingItemInput,
  ShoppingListItem,
  ShoppingListSummary,
  ShoppingListDetail,
  ShoppingIndexEntry,
  Promotion,
  Brochure,
  PromoActivity,
  PromoCriteria,
  PromoFacets,
  StreamEvent,
  PropertyCollectionEvent,
} from './apiTypes'

export type * from './apiTypes'

// Derived from the base the app was built for, so the same code works at the origin root
// and under a reverse-proxy path.
const BASE = `${import.meta.env.BASE_URL.replace(/\/$/, '')}/api/v1`
const TOKEN_KEY = 'dropkeep.token'

// The reverse proxy authenticates users and supplies the bearer token.
export const usesProxyAuth = import.meta.env.VITE_PROXY_AUTH === 'true'

export function getToken(): string {
  return usesProxyAuth ? '' : (localStorage.getItem(TOKEN_KEY) ?? '')
}

export function setToken(token: string) {
  localStorage.setItem(TOKEN_KEY, token.trim())
}

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export async function request<T>(
  path: string,
  init: RequestInit = {},
  responseType: 'json' | 'text' = 'json',
): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(!usesProxyAuth ? { Authorization: `Bearer ${getToken()}` } : {}),
      ...(init.headers ?? {}),
    },
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail ?? body)
    } catch {
      /* keep statusText */
    }
    if (res.status === 401) window.dispatchEvent(new Event('dropkeep:unauthorized'))
    throw new ApiError(res.status, detail)
  }
  if (res.status === 204) return undefined as T
  if (responseType === 'text') return (await res.text()) as T
  return res.json() as Promise<T>
}

const qs = (params: Record<string, unknown>) => {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue
    if (Array.isArray(value)) {
      if (value.length) search.set(key, value.join(','))
    } else {
      search.set(key, String(value))
    }
  }
  const out = search.toString()
  return out ? `?${out}` : ''
}

// ---------------------------------------------------------------- endpoints
export const api = {
  pushSubscriptionStatus: (endpoint: string) =>
    request<{ active: boolean }>('/push/subscriptions/status', {
      method: 'POST',
      body: JSON.stringify({ endpoint }),
    }),
  pushConfig: () =>
    request<{ enabled: boolean; installed: boolean; public_key: string | null; reason: string | null }>(
      '/push/config',
    ),
  subscribePush: (subscription: PushSubscriptionJSON) =>
    request('/push/subscriptions', { method: 'POST', body: JSON.stringify(subscription) }),
  unsubscribePush: (endpoint: string) =>
    request('/push/subscriptions', { method: 'DELETE', body: JSON.stringify({ endpoint }) }),
  exportConfiguration: () => request<Record<string, unknown>>('/transfer/export'),
  importConfiguration: (body: unknown) =>
    request<{ created: number; skipped: number }>('/transfer/import', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  productHistoryCsv: (id: number) => request<string>(`/products/${id}/history.csv`, {}, 'text'),
  listingHistoryCsv: (id: number) => request<string>(`/listings/${id}/history.csv`, {}, 'text'),

  products: (params: Record<string, unknown> = {}) => request<Product[]>(`/products${qs(params)}`),
  product: (id: number) => request<ProductDetail>(`/products/${id}`),
  productHistory: (id: number, range = '3m') =>
    request<ProductHistory>(`/products/${id}/history${qs({ range })}`),
  detachOffer: (offerId: number) =>
    request<{ product_id: number }>(`/offers/${offerId}/detach`, { method: 'POST' }),
  trackUrl: (body: Record<string, unknown>) =>
    request<TrackUrlResult>('/track-url', { method: 'POST', body: JSON.stringify(body) }),

  listings: (params: Record<string, unknown> = {}) => request<Listing[]>(`/listings${qs(params)}`),
  listing: (id: number) =>
    request<{
      listing: Listing
      source: { slug: string; name: string } | null
      history: PricePoint[]
      deal: { discount_pct: number; median: number; metric: string; is_deal: boolean } | null
      area: { city: string; area: string | null } | null
    }>(`/listings/${id}`),
  listingMap: (params: Record<string, unknown> = {}) => request<ListingMap>(`/listing-map${qs(params)}`),
  propertyLocations: (region?: string) =>
    request<{ regions: string[]; cities: { value: string; id: number }[] }>(
      `/property-locations${qs({ region })}`,
    ),
  propertyFacets: (city?: string, region?: string) =>
    request<{
      cities: { value: string; count: number }[]
      districts: { value: string; count: number }[]
      property_types: { value: string; label?: string; count: number }[]
    }>(`/listing-facets${qs({ kind: 'real_estate', city, region })}`),

  watches: (params: Record<string, unknown> = {}) => request<Watch[]>(`/watches${qs(params)}`),
  createWatch: (body: Record<string, unknown>) =>
    request<Watch>('/watches', { method: 'POST', body: JSON.stringify(body) }),
  updateWatch: (id: number, body: Record<string, unknown>) =>
    request<Watch>(`/watches/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteWatch: (id: number) => request<void>(`/watches/${id}`, { method: 'DELETE' }),
  muteWatch: (id: number, hours: number) =>
    request<{ muted_until: string | null }>(`/watches/${id}/mute${qs({ hours })}`, { method: 'POST' }),
  testWatch: (id: number) => request<WatchTestResult[]>(`/watches/${id}/test`, { method: 'POST' }),
  runWatch: (id: number) =>
    request<{ started: boolean; matches?: number; new?: number; sent?: boolean; skipped?: string }>(
      `/watches/${id}/run`,
      { method: 'POST' },
    ),
  previewWatch: (body: Record<string, unknown>) =>
    request<WatchPreview>('/watches/preview', { method: 'POST', body: JSON.stringify(body) }),
  previewPromotionWatch: (criteria: PromoCriteria) =>
    request<{
      total: number
      items: {
        id: number
        title: string
        chain: string
        price_eur: number | null
        discount_pct: number | null
        image_url: string | null
      }[]
    }>('/promotion-watches/preview', { method: 'POST', body: JSON.stringify(criteria) }),

  sources: (params: Record<string, unknown> = {}) => request<Source[]>(`/sources${qs(params)}`),
  sourcesHealth: () => request<SourceHealth[]>('/sources/health'),
  sourceSettings: (id: number) => request<SourceSettings>(`/sources/${id}/settings`),
  updateSourceSettings: (id: number, values: Record<string, string>) =>
    request<SourceSettings>(`/sources/${id}/settings`, { method: 'PUT', body: JSON.stringify({ values }) }),
  updateSource: (id: number, body: Record<string, unknown>) =>
    request<Source>(`/sources/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  runSource: (id: number, query?: string) =>
    request<{ started: boolean }>(`/sources/${id}/run${qs({ query })}`, { method: 'POST' }),
  syncSources: () => request<{ created: number }>('/sources/sync', { method: 'POST' }),

  overview: () => request<Overview>('/analytics/overview'),
  realEstateTrend: (params: Record<string, unknown>) =>
    request<{
      points: { t: string; median_price: number; median_price_per_m2: number | null; count: number }[]
      total: number
    }>(`/analytics/real-estate/trend${qs(params)}`),
  districts: (city?: string) => request<DistrictStat[]>(`/analytics/real-estate/districts${qs({ city })}`),
  deals: (
    params: { hours?: number; limit?: number; scope?: 'all' | 'interests'; min_discount?: number } = {},
  ) => request<Deal[]>(`/analytics/deals${qs(params)}`),

  notifications: (params: Record<string, unknown> = {}) =>
    request<Notification[]>(`/notifications${qs(params)}`),
  retryPushDelivery: (id: number) => request(`/push/deliveries/${id}/retry`, { method: 'POST' }),
  retryNotification: (id: number) => request<Notification>(`/notifications/${id}/retry`, { method: 'POST' }),

  settings: () => request<Record<string, unknown>>('/settings'),
  updateSettings: (values: Record<string, unknown>) =>
    request<Record<string, unknown>>('/settings', { method: 'PATCH', body: JSON.stringify({ values }) }),
  telegramStatus: () =>
    request<{ configured: boolean; paired: boolean; chat_id: string | null; bot_username: string | null }>(
      '/telegram/status',
    ),
  telegramConfigure: (token: string) =>
    request<{ configured: boolean; paired: boolean; bot_username: string | null }>('/telegram/configure', {
      method: 'POST',
      body: JSON.stringify({ token }),
    }),
  telegramPair: () =>
    request<{ code: string; instructions: string; bot_username: string | null; deep_link: string | null }>(
      '/telegram/pair',
      { method: 'POST' },
    ),
  telegramTest: () => request<{ sent: boolean }>('/telegram/test', { method: 'POST' }),
  llmStatus: () =>
    request<{
      available: boolean
      ollama_available: boolean
      embed_model: string
      using_fallback: boolean
      installed_models: string[]
      provider: 'ollama' | 'lm_studio'
      url: string
      chat_model: string
    }>('/llm/status'),
  reindex: () => request<{ updated: number }>('/llm/reindex', { method: 'POST' }),
  backup: () => request<{ backup: string | null }>('/maintenance/backup', { method: 'POST' }),
  housekeeping: () => request<Record<string, unknown>>('/maintenance/housekeeping', { method: 'POST' }),

  promotions: (params: Record<string, unknown>) =>
    request<{ total: number; items: Promotion[] }>(`/promotions${qs(params)}`),
  promotionFacets: (params: Record<string, unknown>) =>
    request<PromoFacets>(`/promotions/facets${qs(params)}`),
  promotionActivity: () => request<PromoActivity>('/promotions/activity'),
  refreshPromotions: () =>
    request<{ started: boolean; already_running: boolean; sources: string[] }>('/promotions/refresh', {
      method: 'POST',
    }),
  brochures: (params: Record<string, unknown>) => request<Brochure[]>(`/brochures${qs(params)}`),

  shoppingLists: () => request<ShoppingListSummary[]>('/shopping-lists'),
  shoppingList: (id: number) => request<ShoppingListDetail>(`/shopping-lists/${id}`),
  shoppingIndex: () => request<ShoppingIndexEntry[]>('/shopping-lists/index'),
  createShoppingList: (name: string) =>
    request<ShoppingListDetail>('/shopping-lists', { method: 'POST', body: JSON.stringify({ name }) }),
  updateShoppingList: (id: number, body: { name?: string; position?: number }) =>
    request<ShoppingListDetail>(`/shopping-lists/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteShoppingList: (id: number) => request<void>(`/shopping-lists/${id}`, { method: 'DELETE' }),
  addShoppingItem: (listId: number, body: ShoppingItemInput) =>
    request<{ item: ShoppingListItem; merged: boolean }>(`/shopping-lists/${listId}/items`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateShoppingItem: (
    listId: number,
    itemId: number,
    body: Partial<
      Pick<ShoppingListItem, 'title' | 'quantity' | 'checked' | 'note' | 'price_eur' | 'position'>
    >,
  ) =>
    request<ShoppingListItem>(`/shopping-lists/${listId}/items/${itemId}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  deleteShoppingItem: (listId: number, itemId: number) =>
    request<void>(`/shopping-lists/${listId}/items/${itemId}`, { method: 'DELETE' }),
  clearCheckedItems: (listId: number) =>
    request<ShoppingListDetail>(`/shopping-lists/${listId}/clear-checked`, { method: 'POST' }),
  uncheckAllItems: (listId: number) =>
    request<ShoppingListDetail>(`/shopping-lists/${listId}/uncheck-all`, { method: 'POST' }),
  shoppingListText: (listId: number) => request<{ text: string }>(`/shopping-lists/${listId}/text`),
}

function streamSse(
  path: string,
  onMessage: (type: string, data: Record<string, unknown>) => void,
  onFailure: (message: string) => void,
): () => void {
  const controller = new AbortController()
  void (async () => {
    try {
      const response = await fetch(`${BASE}${path}`, {
        headers: {
          ...(!usesProxyAuth ? { Authorization: `Bearer ${getToken()}` } : {}),
          Accept: 'text/event-stream',
        },
        signal: controller.signal,
      })
      if (response.status === 401) window.dispatchEvent(new Event('dropkeep:unauthorized'))
      if (!response.ok || !response.body) throw new Error(`Stream failed (${response.status})`)
      const reader = response.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      while (true) {
        const { done, value } = await reader.read()
        buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, '\n')
        let boundary = buffer.indexOf('\n\n')
        while (boundary >= 0) {
          const block = buffer.slice(0, boundary)
          buffer = buffer.slice(boundary + 2)
          let type = 'message'
          const data: string[] = []
          for (const line of block.split('\n')) {
            if (line.startsWith('event:')) type = line.slice(6).trim()
            if (line.startsWith('data:')) data.push(line.slice(5).trimStart())
          }
          if (data.length) onMessage(type, JSON.parse(data.join('\n')))
          boundary = buffer.indexOf('\n\n')
        }
        if (done) break
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        onFailure(error instanceof Error ? error.message : 'Connection lost')
      }
    }
  })()
  return () => controller.abort()
}

export function streamSearch(
  params: Record<string, unknown>,
  onEvent: (event: StreamEvent) => void,
): () => void {
  return streamSse(
    `/search/stream${qs(params)}`,
    (type, data) => onEvent({ type, ...data } as StreamEvent),
    (error) => onEvent({ type: 'error', error }),
  )
}

export function streamPropertyCollection(
  criteria: Record<string, unknown>,
  sourceIds: number[],
  onEvent: (event: PropertyCollectionEvent) => void,
): () => void {
  return streamSse(
    `/listings/collect/stream${qs({
      criteria: JSON.stringify(criteria),
      source_ids: sourceIds,
    })}`,
    (type, data) => {
      if (type === 'failed') {
        onEvent({ type: 'error', error: String(data.error ?? 'Property collection failed') })
      } else {
        onEvent({ type, ...data } as PropertyCollectionEvent)
      }
    },
    (error) => onEvent({ type: 'error', error }),
  )
}
