import { request } from './api'

export type FieldRule = { selector: string; attr?: string; multiple?: boolean }
/** A value a source needs from whoever installs it; stored on the instance, never in the pack. */
export type SettingField = {
  id: string
  label: string
  type?: 'text' | 'secret' | 'number' | 'choice'
  required?: boolean
  hint?: string
  placeholder?: string
  default?: string
  options?: string[]
}

type SearchRule = { url: string; headers?: Record<string, string>; max_pages?: number; page_start?: number }

export type PackSource = {
  id: string
  name: string
  country: string
  language: string
  currency: string
  timezone: string
  kind: string
  base_url: string
  allowed_hosts?: string[]
  decimal_separator?: string
  settings?: SettingField[]
  adapter:
    | {
        type: 'html'
        search: SearchRule
        item: string
        fields: Record<string, FieldRule>
        detail?: Record<string, FieldRule>
      }
    | {
        type: 'json'
        search: SearchRule
        items: string
        fields: Record<string, string>
        detail?: Record<string, string>
      }
    | { type: 'builtin'; name: string }
}
export type SourcePack = {
  schema_version: 1
  id: string
  name: string
  version: string
  description?: string
  license?: string
  maintainer?: string
  homepage?: string
  countries?: string[]
  sources: PackSource[]
}
/** What the preview saw on the fetched page, to explain an empty result. */
export type PreviewDiagnostics = {
  status: number | null
  cards_matched: number
  empty_fields: string[]
}
export type RemovedSource = {
  id: string
  name: string
  removed: boolean
  disabled: boolean
  reason?: string
}
export type PackPreview = {
  pack: SourcePack
  sources: { id: string; name: string; country: string; state: string }[]
}
/** Where a pack added from a link came from, and what the daily check found. */
export type PackOrigin = {
  url: string
  known?: string[]
  dropped?: string[]
  update?: { version: string; updated: number; added: number; dropped: number } | null
  check_error?: string | null
  checked_at?: string
}
export type InstalledPack = { document: SourcePack; can_rollback: boolean; origin: PackOrigin | null }
export type LinkResult =
  | { kind: 'repo'; repo: string; packs: { name: string; url: string }[] }
  | { kind: 'pack'; url: string; document: string }
type NamedSource = { id: string; name: string }
export type RefreshPlan = {
  pack_id: string
  name: string
  from_version: string
  to_version: string
  updated: NamedSource[]
  added: NamedSource[]
  dropped: NamedSource[]
  changed: boolean
}
export type Regional = {
  configured: boolean
  /** False only on an empty installation that has not been through the wizard. */
  setup_complete: boolean
  /** Every currency an exchange rate is available for. */
  currencies: string[]
  locale: string
  timezone: string
  currency: string
  rate: number | null
  rate_note: string
}

export const packsApi = {
  bundled: () => request<SourcePack[]>('/source-packs/bundled'),
  installed: () => request<InstalledPack[]>('/source-packs'),
  preview: (document: string) =>
    request<PackPreview>('/source-packs/preview', {
      method: 'POST',
      body: JSON.stringify({ document }),
    }),
  /** `origin` is the link the pack came from and every store id it offered. */
  install: (
    pack: SourcePack,
    conflicts: string,
    activate: boolean,
    origin?: { url: string; known: string[] },
  ) =>
    request('/source-packs/import', {
      method: 'POST',
      body: JSON.stringify({
        document: JSON.stringify(pack),
        conflicts,
        activate,
        origin_url: origin?.url ?? null,
        origin_known: origin?.known ?? [],
      }),
    }),
  fromLink: (url: string) =>
    request<LinkResult>('/source-packs/link', { method: 'POST', body: JSON.stringify({ url }) }),
  refreshPreview: (id: string) =>
    request<{ plan: RefreshPlan; document: string }>(
      `/source-packs/${encodeURIComponent(id)}/refresh/preview`,
      { method: 'POST' },
    ),
  applyRefresh: (id: string, document: string) =>
    request<RefreshPlan>(`/source-packs/${encodeURIComponent(id)}/refresh`, {
      method: 'POST',
      body: JSON.stringify({ document }),
    }),
  exportPack: (id: string, sourceIds?: string[]) => {
    const query = sourceIds?.length
      ? `?${sourceIds.map((value) => `source=${encodeURIComponent(value)}`).join('&')}`
      : ''
    return request<SourcePack>(`/source-packs/${encodeURIComponent(id)}/export${query}`)
  },
  removeSource: (packId: string, sourceId: string) =>
    request<RemovedSource>(
      `/source-packs/${encodeURIComponent(packId)}/sources/${encodeURIComponent(sourceId)}`,
      { method: 'DELETE' },
    ),
  removePack: (packId: string) =>
    request<{ removed: string; sources: RemovedSource[] }>(`/source-packs/${encodeURIComponent(packId)}`, {
      method: 'DELETE',
    }),
  rollback: (id: string) =>
    request(`/source-packs/${encodeURIComponent(id)}/rollback`, {
      method: 'POST',
    }),
  disable: (id: string) =>
    request(`/source-packs/${encodeURIComponent(id)}/disable`, {
      method: 'POST',
    }),
  test: (
    source: PackSource,
    query: string,
    url?: string,
    values: Record<string, string> = {},
    packId?: string,
  ) =>
    request<{
      items: {
        title: string
        price: number | null
        currency: string
        url: string
      }[]
      degraded: boolean
      diagnostics?: PreviewDiagnostics
    }>('/source-packs/test', {
      method: 'POST',
      body: JSON.stringify({ source, query, url: url || null, values, pack_id: packId || null }),
    }),
  regional: () => request<Regional>('/regional'),
  saveRegional: (values: Pick<Regional, 'locale' | 'timezone' | 'currency'>) =>
    request<Regional>('/regional', {
      method: 'PUT',
      body: JSON.stringify(values),
    }),
  finishSetup: () => request<Regional>('/regional/setup-complete', { method: 'POST' }),
  pair: (code: string) =>
    request<{ token: string }>('/setup/pair', {
      method: 'POST',
      body: JSON.stringify({ code }),
    }),
}
