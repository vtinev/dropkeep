/**
 * Typed API client.
 *
 * The token lives in localStorage: this app is meant for a LAN or Tailscale
 * address with a single user, so there is no login flow to speak of - just a
 * token you paste once.
 */

// Derived from the base the app was built for, so the same code works at the origin root
// and under a reverse-proxy path.
const BASE = `${import.meta.env.BASE_URL.replace(/\/$/, '')}/api/v1`
const TOKEN_KEY = 'pricewatch.token'

// This build is reached through the hub session; its relay supplies the bearer.
export const usesHubSession = import.meta.env.BASE_URL.replace(/\/$/, '') === '/modules/pricewatch/app'

export function getToken(): string {
  return usesHubSession ? '' : (localStorage.getItem(TOKEN_KEY) ?? '')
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

async function request<T>(path: string, init: RequestInit = {}, responseType: 'json' | 'text' = 'json'): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(!usesHubSession ? { Authorization: `Bearer ${getToken()}` } : {}),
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
    if (res.status === 401) window.dispatchEvent(new Event('pricewatch:unauthorized'))
    throw new ApiError(res.status, detail)
  }
  if (res.status === 204) return undefined as T
  if (responseType === 'text') return await res.text() as T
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

// ---------------------------------------------------------------- types
export type ListingMapItem = { id: number; title: string; price_eur: number | null; area_m2: number | null; rooms: number | null; property_type: string | null }
export type ListingMapGroup = {
  key: string
  city: string
  /** Neighbourhood, quarter or village; null when the adverts only name the city. */
  area: string | null
  precision: 'area' | 'city'
  lat: number
  lon: number
  count: number
  min_price: number | null
  max_price: number | null
  /** Raw district values behind this group, for filtering the list to it. */
  districts: string[]
  items: ListingMapItem[]
}
export type ListingMap = { total: number; placed: number; groups: ListingMapGroup[] }
export type SearchResult = {
  kind: 'offer' | 'listing'
  id: number | null
  source_slug: string
  source_name: string
  title: string
  url: string
  price: number | null
  currency: string
  price_eur: number | null
  image_url: string | null
  condition: string
  location: string | null
  seller: string | null
  product_id: number | null
  posted_at: string | null
  has_history: boolean
  relevance_score: number
  last_seen_at?: string | null
  shipping_eur?: number | null
  source_attention?: boolean
}

export type Deal = {
  sample?: number
  kind: 'offer' | 'listing'
  listing_id?: number
  offer_id?: number
  product_id?: number | null
  title: string
  url: string
  price_eur: number
  discount_pct: number
  median: number
  metric: string
  source_name?: string | null
}

export type Offer = {
  id: number
  source_id: number
  product_id: number | null
  url: string
  title: string
  image_url: string | null
  seller: string | null
  condition: string
  current_price: number | null
  currency: string
  current_price_eur: number | null
  shipping_eur: number | null
  in_stock: boolean
  is_active: boolean
  first_seen_at: string
  last_seen_at: string
}

export type Product = {
  id: number
  title: string
  brand: string | null
  model: string | null
  category: string | null
  image_url: string | null
  attrs: Record<string, unknown>
}

export type ProductDetail = Product & {
  offers: Offer[]
  best_price_eur: number | null
  lowest_ever_eur: number | null
  highest_ever_eur: number | null
}

export type Listing = {
  id: number
  source_id: number
  kind: string
  url: string
  title: string
  description: string | null
  price: number | null
  currency: string
  price_eur: number | null
  location: string | null
  city: string | null
  district: string | null
  lat: number | null
  lon: number | null
  property_type: string | null
  area_m2: number | null
  rooms: number | null
  floor: number | null
  total_floors: number | null
  year_built: number | null
  price_per_m2_eur: number | null
  images: string[]
  attrs: Record<string, unknown>
  condition: string
  seller: string | null
  status: string
  posted_at: string | null
  first_seen_at: string
  last_seen_at: string
  duplicate_of_id: number | null
}

export type Watch = {
  id: number
  type: 'product' | 'search' | 'real_estate' | 'promotion'
  name: string
  enabled: boolean
  product_id: number | null
  target_price_eur: number | null
  notify_on: string
  drop_threshold_pct: number
  query: string | null
  source_ids: number[]
  criteria: Record<string, unknown>
  notify_instant: boolean
  include_in_digest: boolean
  muted_until: string | null
  last_checked_at: string | null
  last_triggered_at: string | null
  check_interval_minutes: number
  created_at: string
}

export type WatchPreview = { total: number; more: boolean; items: WatchTestResult[] }

export type WatchTestResult = {
  kind: 'offer' | 'listing' | 'promotion'
  id: number
  title: string
  url: string
  price_eur: number | null
  source_name: string
  seller: string | null
}

export type Source = {
  id: number
  slug: string
  name: string
  kind: string
  base_url: string
  country: string
  enabled: boolean
  default_tier: string
  rate_limit_rps: number
  schedule_minutes: number
  last_run_at: string | null
  last_status: string | null
  consecutive_blocks: number
  cooldown_until: string | null
  needs_attention: boolean
  config: { opt_in?: boolean; notes?: string; [key: string]: unknown }
}

export type ScrapeRun = {
  id: number
  source_id: number
  trigger: string
  started_at: string
  finished_at: string | null
  status: string
  tier_used: string | null
  items_found: number
  items_new: number
  items_changed: number
  requests_made: number
  used_llm_fallback: boolean
  errors: string[]
  notes: string | null
}

export type SourceHealth = Source & {
  last_run: ScrapeRun | null
  run_counts: Record<string, number>
  in_cooldown: boolean
}

export type PricePoint = { t: string; price: number; in_stock?: boolean }

export type ProductHistory = {
  series: { offer_id: number; source_id: number; source: string; slug: string; points: PricePoint[] }[]
  best: PricePoint[]
  stats: { min: number | null; max: number | null; avg: number | null; median: number | null; points: number }
}

export type Overview = {
  products: number
  offers: number
  listings: number
  real_estate: number
  price_points: number
  new_last_24h: number
  sources_enabled: number
  sources_attention: number
}

export type Notification = {
  id: number
  watch_id: number | null
  event: string
  status: string
  payload: Record<string, unknown>
  created_at: string
  sent_at: string | null
  attempts: number
  error: string | null
  channel: string
  push_deliveries: { id: number; subscription_id: number; status: string; attempts: number; error: string | null }[]
}

export type MatchCandidate = {
  id: number
  offer_id: number
  product_id: number
  similarity: number
  verdict: string | null
  reason: string | null
  status: string
  created_at: string
  offer: {
    title: string
    url: string
    image_url: string | null
    source_name: string
    source_kind: string
    seller: string | null
    price_eur: number | null
    condition: string
  }
  product: {
    id: number
    title: string
    image_url: string | null
    best_price_eur: number | null
    offer_count: number
    offers: { id: number; title: string; url: string; source_name: string; price_eur: number | null }[]
  }
}

export type TrackUrlResult = {
  kind: 'product' | 'listing'
  created: boolean
  watch_id: number
  product_id?: number
  listing_id?: number
  offer_id?: number
  title: string
  price_eur: number | null
}

export type DistrictStat = {
  district: string
  median_price_per_m2: number
  min_price_per_m2: number
  max_price_per_m2: number
  count: number
}

// ---------------------------------------------------------------- endpoints
export const api = {
  pushSubscriptionStatus: (endpoint: string) => request<{ active: boolean }>('/push/subscriptions/status', { method: 'POST', body: JSON.stringify({ endpoint }) }),
  pushConfig: () => request<{ enabled: boolean; installed: boolean; public_key: string | null; reason: string | null }>('/push/config'),
  subscribePush: (subscription: PushSubscriptionJSON) => request('/push/subscriptions', { method: 'POST', body: JSON.stringify(subscription) }),
  unsubscribePush: (endpoint: string) => request('/push/subscriptions', { method: 'DELETE', body: JSON.stringify({ endpoint }) }),
  exportConfiguration: () => request<Record<string, unknown>>('/transfer/export'),
  importConfiguration: (body: unknown) => request<{ created: number; skipped: number }>('/transfer/import', { method: 'POST', body: JSON.stringify(body) }),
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
  propertyLocations: (region?: string) => request<{ regions: string[]; cities: { value: string; id: number }[] }>(`/property-locations${qs({ region })}`),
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
    request<{ started: boolean; matches?: number; new?: number; sent?: boolean; skipped?: string }>(`/watches/${id}/run`, { method: 'POST' }),
  previewWatch: (body: Record<string, unknown>) =>
    request<WatchPreview>('/watches/preview', { method: 'POST', body: JSON.stringify(body) }),
  previewPromotionWatch: (criteria: PromoCriteria) =>
    request<{ total: number; items: { id: number; title: string; chain: string; price_eur: number | null; discount_pct: number | null; image_url: string | null }[] }>(
      '/promotion-watches/preview', { method: 'POST', body: JSON.stringify(criteria) },
    ),

  sources: (params: Record<string, unknown> = {}) => request<Source[]>(`/sources${qs(params)}`),
  sourcesHealth: () => request<SourceHealth[]>('/sources/health'),
  updateSource: (id: number, body: Record<string, unknown>) =>
    request<Source>(`/sources/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  runSource: (id: number, query?: string) =>
    request<{ started: boolean }>(`/sources/${id}/run${qs({ query })}`, { method: 'POST' }),
  syncSources: () => request<{ created: number }>('/sources/sync', { method: 'POST' }),

  matches: (status = 'pending') => request<MatchCandidate[]>(`/matches${qs({ status })}`),
  decideMatch: (id: number, decision: 'approve' | 'reject') =>
    request<{ status: string }>(`/matches/${id}/${decision}`, { method: 'POST' }),

  overview: () => request<Overview>('/analytics/overview'),
  realEstateTrend: (params: Record<string, unknown>) =>
    request<{ points: { t: string; median_price: number; median_price_per_m2: number | null; count: number }[]; total: number }>(
      `/analytics/real-estate/trend${qs(params)}`,
    ),
  districts: (city?: string) => request<DistrictStat[]>(`/analytics/real-estate/districts${qs({ city })}`),
  deals: (params: { hours?: number; limit?: number; scope?: 'all' | 'interests'; min_discount?: number } = {}) =>
    request<Deal[]>(`/analytics/deals${qs(params)}`),

  notifications: (params: Record<string, unknown> = {}) =>
    request<Notification[]>(`/notifications${qs(params)}`),
  retryPushDelivery: (id: number) => request(`/push/deliveries/${id}/retry`, { method: 'POST' }),
  retryNotification: (id: number) => request<Notification>(`/notifications/${id}/retry`, { method: 'POST' }),

  settings: () => request<Record<string, unknown>>('/settings'),
  updateSettings: (values: Record<string, unknown>) =>
    request<Record<string, unknown>>('/settings', { method: 'PATCH', body: JSON.stringify({ values }) }),
  telegramStatus: () =>
    request<{ configured: boolean; paired: boolean; chat_id: string | null; bot_username: string | null }>('/telegram/status'),
  telegramConfigure: (token: string) =>
    request<{ configured: boolean; paired: boolean; bot_username: string | null }>('/telegram/configure', {
      method: 'POST', body: JSON.stringify({ token }),
    }),
  telegramPair: () => request<{ code: string; instructions: string; bot_username: string | null; deep_link: string | null }>('/telegram/pair', { method: 'POST' }),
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
  promotionFacets: (params: Record<string, unknown>) => request<PromoFacets>(`/promotions/facets${qs(params)}`),
  promotionActivity: () => request<PromoActivity>('/promotions/activity'),
  refreshPromotions: () =>
    request<{ started: boolean; already_running: boolean; sources: string[] }>('/promotions/refresh', { method: 'POST' }),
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
    request<{ item: ShoppingListItem; merged: boolean }>(`/shopping-lists/${listId}/items`, { method: 'POST', body: JSON.stringify(body) }),
  updateShoppingItem: (listId: number, itemId: number, body: Partial<Pick<ShoppingListItem, 'title' | 'quantity' | 'checked' | 'note' | 'price_eur' | 'position'>>) =>
    request<ShoppingListItem>(`/shopping-lists/${listId}/items/${itemId}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteShoppingItem: (listId: number, itemId: number) =>
    request<void>(`/shopping-lists/${listId}/items/${itemId}`, { method: 'DELETE' }),
  clearCheckedItems: (listId: number) =>
    request<ShoppingListDetail>(`/shopping-lists/${listId}/clear-checked`, { method: 'POST' }),
  uncheckAllItems: (listId: number) =>
    request<ShoppingListDetail>(`/shopping-lists/${listId}/uncheck-all`, { method: 'POST' }),
  shoppingListText: (listId: number) => request<{ text: string }>(`/shopping-lists/${listId}/text`),
}

// ---------------------------------------------------------------- shopping lists
export type ShoppingKind = 'promotion' | 'offer' | 'product' | 'listing' | 'custom'

export type ShoppingItemInput = {
  kind: ShoppingKind
  ref_id?: number | null
  title?: string
  store?: string | null
  price_eur?: number | null
  unit?: string | null
  quantity?: number
  note?: string | null
  /** Custom lines: link and picture of a search result that is not stored yet. */
  url?: string | null
  image_url?: string | null
}

export type ShoppingListItem = {
  id: number
  list_id: number
  kind: ShoppingKind
  ref_id: number | null
  title: string
  store: string | null
  chain: string | null
  url: string | null
  image_url: string | null
  price_eur: number | null
  old_price_eur: number | null
  /** Price of the referenced promotion or offer now, when it is still known. */
  current_price_eur: number | null
  unit: string | null
  valid_to: string | null
  /** false: the offer ended or is gone; null: unknown (custom lines, products). */
  available: boolean | null
  quantity: number
  checked: boolean
  note: string | null
  position: number
  line_total_eur: number | null
  created_at: string
}

export type ShoppingListSummary = {
  id: number
  name: string
  position: number
  item_count: number
  open_count: number
  total_eur: number
  unpriced_count: number
  updated_at: string
}

export type ShoppingListDetail = ShoppingListSummary & { items: ShoppingListItem[] }

export type ShoppingIndexEntry = { kind: ShoppingKind; ref_id: number | null; url: string | null; list_id: number; item_id: number }

// ---------------------------------------------------------------- promotions
export type Promotion = {
  id: number
  chain: string
  chain_name: string
  title: string
  brand: string | null
  url: string | null
  image_url: string | null
  price_eur: number | null
  old_price_eur: number | null
  discount_pct: number | null
  unit: string | null
  category: string
  loyalty: string | null
  valid_from: string | null
  valid_to: string | null
  first_seen_at: string
  /** How this price compares with the chain's earlier promotions of the product. */
  insight?: PriceInsight | null
}

export type PriceInsight = {
  kind: 'best' | 'same' | 'worse' | 'inflated'
  label: string
  lowest_eur: number
  lowest_on: string
}

export type Brochure = {
  id: number
  chain: string
  chain_name: string
  title: string
  url: string
  pdf_url: string | null
  cover_url: string | null
  page_count: number | null
  valid_from: string | null
  valid_to: string | null
  upcoming: boolean
}

export type PromoStore = {
  slug: string
  name: string
  segment: string
  website: string
  color: string
  count: number
  has_brochures: boolean
  has_offers: boolean
}

export type PromoStatus = {
  refreshing: boolean
  last_updated: string | null
  sources: { slug: string; name: string; enabled: boolean; last_run_at: string | null; last_status: string | null }[]
}

export type PromoActivitySource = {
  slug: string
  name: string
  state: 'queued' | 'running' | 'done'
  trigger: string
  started_at: string | null
  finished_at: string | null
  status: 'ok' | 'degraded' | 'blocked' | 'error' | 'skipped' | null
  promotions: number | null
  brochures: number | null
  requests: number | null
  error: string | null
  seconds: number | null
}

export type AiCall = { kind: 'generate' | 'vision' | 'embed'; model: string; images?: number; purpose: string | null; seconds: number }

export type PromoActivity = {
  active: boolean
  refreshing: boolean
  refresh: { started_at: string; finished_at: string | null; total: number } | null
  done: number
  sources: PromoActivitySource[]
  brochure: {
    brochure_id: number
    chain: string
    title: string
    reader: 'vision' | 'text'
    page: number
    pages: number | null
    items: number
    seconds: number
  } | null
  brochure_queue: number
  ai: {
    provider: string
    model: string
    vision_model: string
    available: boolean | null
    calls: number
    failed: number
    avg_seconds: number | null
    tokens_in: number
    tokens_out: number
    waiting: number
    active: AiCall[]
    last: (Omit<AiCall, 'seconds' | 'images'> & { seconds: number; ok: boolean }) | null
    calls_this_refresh: number | null
  }
  events: { at: string; text: string; tone: 'info' | 'ok' | 'warn' }[]
}

export type PromoSchedule = { mode: 'daily' | 'weekly' | 'interval'; times: string[]; days: number[] }

export type PromoCriteria = {
  keywords: string[]
  /** Leave out offers whose title matches any of these. */
  exclude: string[]
  chains: string[]
  categories: string[]
  min_discount: number | null
  max_price_eur: number | null
  hide_card_only: boolean
  /** Skip offers whose price history says the discount is not real. */
  skip_suspicious: boolean
  only_new: boolean
  schedule: PromoSchedule
}

export type PromoFacets = PromoStatus & {
  categories: { key: string; label: string; count: number }[]
  stores: PromoStore[]
  segments: { key: string; label: string }[]
}

// ---------------------------------------------------------------- SSE search
export type StreamEvent =
  | { type: 'progress'; stage: 'query' | 'ranking'; status: 'active' | 'complete'; label: string; detail?: string; method?: 'ai' | 'rules' }
  | { type: 'start'; sources: string[]; query: string; filters: Record<string, unknown> }
  | { type: 'results'; source: string; error: string | null; results: SearchResult[] }
  | { type: 'done'; total: number }
  | { type: 'error'; error: string }

function streamSse(
  path: string,
  onMessage: (type: string, data: Record<string, unknown>) => void,
  onFailure: (message: string) => void,
): () => void {
  const controller = new AbortController()
  void (async () => {
    try {
      const response = await fetch(`${BASE}${path}`, {
        headers: { ...(!usesHubSession ? { Authorization: `Bearer ${getToken()}` } : {}), Accept: 'text/event-stream' },
        signal: controller.signal,
      })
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

export type PropertyCollectionEvent =
  | { type: 'progress'; stage: 'preparing'; status: 'active'; label: string; detail: string }
  | { type: 'ai'; available: boolean; provider: string | null; label: string; detail: string }
  | { type: 'start'; sources: { slug: string; name: string }[] }
  | { type: 'source'; source: string; status: string; found: number; new: number; changed: number; error?: string | null }
  | { type: 'done'; found: number; new: number; changed: number }
  | { type: 'error'; error: string }

export function streamPropertyCollection(
  criteria: Record<string, unknown>,
  sourceId: number | undefined,
  onEvent: (event: PropertyCollectionEvent) => void,
): () => void {
  return streamSse(`/listings/collect/stream${qs({
    criteria: JSON.stringify(criteria),
    source_id: sourceId,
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
