import { request } from './api'

export type FieldRule = { selector: string; attr?: string; multiple?: boolean }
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
  adapter:
    | {
        type: 'html'
        search: { url: string }
        item: string
        fields: Record<string, FieldRule>
        detail?: Record<string, FieldRule>
      }
    | {
        type: 'json'
        search: { url: string }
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
  installed: () => request<{ document: SourcePack; can_rollback: boolean }[]>('/source-packs'),
  preview: (document: string) =>
    request<PackPreview>('/source-packs/preview', {
      method: 'POST',
      body: JSON.stringify({ document }),
    }),
  install: (pack: SourcePack, conflicts: string, activate: boolean) =>
    request('/source-packs/import', {
      method: 'POST',
      body: JSON.stringify({
        document: JSON.stringify(pack),
        conflicts,
        activate,
      }),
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
  test: (source: PackSource, query: string, url?: string) =>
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
      body: JSON.stringify({ source, query, url: url || null }),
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
