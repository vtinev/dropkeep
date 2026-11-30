/** Response and request shapes of the PriceWatch API. */

// ---------------------------------------------------------------- types
export type ListingMapItem = {
  id: number
  title: string
  price_eur: number | null
  area_m2: number | null
  rooms: number | null
  property_type: string | null
}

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
  push_deliveries: {
    id: number
    subscription_id: number
    status: string
    attempts: number
    error: string | null
  }[]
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

export type ShoppingIndexEntry = {
  kind: ShoppingKind
  ref_id: number | null
  url: string | null
  list_id: number
  item_id: number
}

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
  sources: {
    slug: string
    name: string
    enabled: boolean
    last_run_at: string | null
    last_status: string | null
  }[]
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

export type AiCall = {
  kind: 'generate' | 'vision' | 'embed'
  model: string
  images?: number
  purpose: string | null
  seconds: number
}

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
  | {
      type: 'progress'
      stage: 'query' | 'ranking'
      status: 'active' | 'complete'
      label: string
      detail?: string
      method?: 'ai' | 'rules'
    }
  | { type: 'start'; sources: string[]; query: string; filters: Record<string, unknown> }
  | { type: 'results'; source: string; error: string | null; results: SearchResult[] }
  | { type: 'done'; total: number }
  | { type: 'error'; error: string }

export type PropertyCollectionEvent =
  | { type: 'progress'; stage: 'preparing'; status: 'active'; label: string; detail: string }
  | { type: 'ai'; available: boolean; provider: string | null; label: string; detail: string }
  | { type: 'start'; sources: { slug: string; name: string }[] }
  | {
      type: 'source'
      source: string
      status: string
      found: number
      new: number
      changed: number
      error?: string | null
    }
  | { type: 'done'; found: number; new: number; changed: number }
  | { type: 'error'; error: string }
