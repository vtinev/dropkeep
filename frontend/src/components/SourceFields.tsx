import { useState } from 'react'
import type { ReactNode } from 'react'
import { Input, Select } from './ui'
import type { PackSource } from '@/lib/packs'

type StoreKey = 'id' | 'name' | 'country' | 'language' | 'currency' | 'timezone' | 'base_url'

const STORE_FIELDS: { key: StoreKey; label: string; hint: string; required?: boolean }[] = [
  {
    key: 'name',
    label: 'Store name',
    hint: 'How the store appears in search results and alerts.',
    required: true,
  },
  {
    key: 'id',
    label: 'Store ID',
    hint: 'Lowercase letters, digits and _ . -. Keep it the same when you fix the rules later.',
    required: true,
  },
  {
    key: 'base_url',
    label: 'Store address',
    hint: "The shop's home page, for example https://shop.example.",
    required: true,
  },
  { key: 'country', label: 'Country code', hint: 'Two letters, for example DE or US.', required: true },
  { key: 'currency', label: 'Currency code', hint: 'Three letters, for example EUR or USD.' },
  { key: 'language', label: 'Language code', hint: 'For example de or en.' },
  { key: 'timezone', label: 'Store timezone', hint: 'For example Europe/Berlin.' },
]

const SELECTOR_FIELDS = [
  {
    key: 'title',
    label: 'Product name',
    hint: 'Inside one product box: the element holding the name, for example h2.',
  },
  {
    key: 'url',
    label: 'Product link',
    hint: 'Inside one product box: the link to the product page, usually a.',
  },
  {
    key: 'price',
    label: 'Price',
    hint: 'Inside one product box: the element showing the price, for example .price.',
  },
] as const

/** Reasons the preview cannot run yet, in the order the form shows the fields. */
export function missingRequired(source: PackSource): string[] {
  if (source.adapter.type === 'builtin') return []
  const missing = STORE_FIELDS.filter((field) => field.required && !source[field.key]?.trim()).map(
    (field) => field.label,
  )
  // A catalogue page without {query} is allowed; the form only warns about it.
  if (!source.adapter.search.url.trim()) missing.push('Search address')
  if (source.adapter.type === 'html') {
    if (!source.adapter.item.trim()) missing.push('Product box')
    for (const field of SELECTOR_FIELDS)
      if (field.key !== 'price' && !source.adapter.fields[field.key]?.selector.trim())
        missing.push(field.label)
  }
  return missing
}

function Field({
  label,
  hint,
  required,
  wide,
  warning,
  children,
}: {
  label: string
  hint: string
  required?: boolean
  wide?: boolean
  warning?: string
  children: ReactNode
}) {
  return (
    <label className={`space-y-1 text-xs muted ${wide ? 'sm:col-span-2' : ''}`}>
      <span className="font-medium text-[var(--text)]">
        {label}
        {required && (
          <span aria-hidden className="text-[var(--color-up)]">
            {' '}
            *
          </span>
        )}
        {required && <span className="sr-only"> (required)</span>}
      </span>
      {children}
      <span className="block">{hint}</span>
      {warning && (
        <span role="alert" className="block text-[var(--color-up)]">
          {warning}
        </span>
      )}
    </label>
  )
}

/** The guided form for one store's rules; advanced options stay in the JSON editor. */
export function SourceFields({
  source,
  update,
}: {
  source: PackSource
  update: (source: PackSource) => void
}) {
  const [searchTouched, setSearchTouched] = useState(false)
  if (source.adapter.type === 'builtin')
    return (
      <p className="text-sm muted">
        This store uses a reviewed adapter bundled with PriceWatch. Its extraction code is maintained with the
        application.
      </p>
    )
  const adapter = source.adapter
  const searchWarning =
    searchTouched && adapter.search.url.trim() && !adapter.search.url.includes('{query}')
      ? 'Without {query} every search shows the same page. Fine for a catalogue list; for a shop search, put {query} where your search words appear.'
      : undefined
  return (
    <div className="space-y-3">
      <p className="text-xs muted">
        Fields marked * are required. Fill them in, then use Preview products to check the result.
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        {STORE_FIELDS.map((field) => (
          <Field key={field.key} label={field.label} hint={field.hint} required={field.required}>
            <Input
              value={source[field.key]}
              aria-required={field.required}
              onChange={(e) =>
                update({
                  ...source,
                  [field.key]: e.target.value,
                  ...(field.key === 'base_url' ? { allowed_hosts: [] } : {}),
                })
              }
            />
          </Field>
        ))}
        <Field label="Decimal separator" hint="How the shop writes prices.">
          <Select
            value={source.decimal_separator ?? '.'}
            onChange={(e) => update({ ...source, decimal_separator: e.target.value })}
          >
            <option value=".">Dot: 1,299.95</option>
            <option value=",">Comma: 1.299,95</option>
          </Select>
        </Field>
        <Field
          label="Search address"
          required
          wide
          warning={searchWarning}
          hint="Search the shop for anything and copy the address from your browser. Replace your search words with {query}. If the address contains a page number, replace it with {page}."
        >
          <Input
            value={adapter.search.url}
            aria-required
            placeholder="https://shop.example/search?q={query}"
            onBlur={() => setSearchTouched(true)}
            onChange={(e) =>
              update({
                ...source,
                adapter: { ...adapter, search: { ...adapter.search, url: e.target.value } },
              })
            }
          />
        </Field>
        {adapter.type === 'html' && (
          <>
            <Field
              label="Product box"
              required
              wide
              hint="The CSS selector that matches one product in the search results. In your browser, right-click a product, choose Inspect, and copy the selector of the box around it."
            >
              <Input
                value={adapter.item}
                aria-required
                onChange={(e) => update({ ...source, adapter: { ...adapter, item: e.target.value } })}
              />
            </Field>
            {SELECTOR_FIELDS.map((field) => (
              <Field key={field.key} label={field.label} hint={field.hint} required={field.key !== 'price'}>
                <Input
                  value={adapter.fields[field.key]?.selector ?? ''}
                  aria-required={field.key !== 'price'}
                  onChange={(e) =>
                    update({
                      ...source,
                      adapter: {
                        ...adapter,
                        fields: {
                          ...adapter.fields,
                          [field.key]: {
                            ...adapter.fields[field.key],
                            selector: e.target.value,
                            ...(field.key === 'url' ? { attr: 'href' } : {}),
                          },
                        },
                      },
                    })
                  }
                />
              </Field>
            ))}
          </>
        )}
      </div>
    </div>
  )
}
