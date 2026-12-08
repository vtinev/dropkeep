import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Copy, Link2, Plus, Upload } from 'lucide-react'
import { Badge, Button, ErrorNote, Input, Select, useToast } from './ui'
import { packsApi } from '@/lib/packs'
import { cn, currencyCode } from '@/lib/format'
import type { LinkResult, PackPreview, PackSource, PreviewDiagnostics, SourcePack } from '@/lib/packs'
import { InstalledPacks } from './InstalledPacks'
import { missingRequired, SourceFields } from './SourceFields'
import { readableProblems } from './watchParts'

const DEMO_PACK_ID = 'demo.books'

const packCountries = (pack: SourcePack) =>
  [...new Set(pack.sources.map((source) => source.country).filter(Boolean))].sort().join(', ')

const newPack = (): SourcePack => ({
  schema_version: 1,
  id: 'local.stores',
  name: 'My stores',
  version: '1.0.0',
  sources: [
    {
      id: 'my_store',
      name: 'My store',
      country: '',
      language: 'en',
      currency: currencyCode(),
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      kind: 'retailer',
      base_url: 'https://shop.example',
      adapter: {
        type: 'html',
        search: { url: 'https://shop.example/search?q={query}' },
        item: '.product',
        fields: {
          title: { selector: '.title' },
          url: { selector: 'a', attr: 'href' },
          price: { selector: '.price' },
        },
        detail: { title: { selector: 'h1' }, price: { selector: '.price' } },
      },
    },
  ],
})

export function SourcePacks() {
  const client = useQueryClient()
  const toast = useToast()
  const installed = useQuery({
    queryKey: ['source-packs'],
    queryFn: packsApi.installed,
  })
  const bundled = useQuery({
    queryKey: ['bundled-packs'],
    queryFn: packsApi.bundled,
  })
  const [document, setDocument] = useState<string | null>(null)
  const [preview, setPreview] = useState<PackPreview | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [conflicts, setConflicts] = useState('keep')
  const [activate, setActivate] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [sourceIndex, setSourceIndex] = useState(0)
  const [query, setQuery] = useState('')
  const [url, setUrl] = useState('')
  const [dragging, setDragging] = useState(false)
  const [linkOpen, setLinkOpen] = useState(false)
  const [link, setLink] = useState('')
  const [repo, setRepo] = useState<Extract<LinkResult, { kind: 'repo' }> | null>(null)
  /** The link the document in the editor came from; cleared for files and new packs. */
  const [origin, setOrigin] = useState<string | null>(null)
  const [diagnostics, setDiagnostics] = useState<PreviewDiagnostics | null>(null)
  const [items, setItems] = useState<Awaited<ReturnType<typeof packsApi.test>>['items'] | null>(null)
  const refresh = () => {
    client.invalidateQueries({ queryKey: ['source-packs'] })
    client.invalidateQueries({ queryKey: ['sources-health'] })
    client.invalidateQueries({ queryKey: ['sources'] })
  }
  const change = (text: string) => {
    setDocument(text)
    setPreview(null)
    setItems(null)
    setError('')
  }
  const edit = (pack: SourcePack) => {
    change(JSON.stringify(pack, null, 2))
    setOrigin(null)
    setSourceIndex(0)
    setConflicts('keep')
    setActivate(false)
  }
  const action = async (work: () => Promise<void>) => {
    setBusy(true)
    setError('')
    try {
      await work()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      setBusy(false)
    }
  }
  const importFile = (file: File) =>
    void action(async () => {
      if (file.size > 1_000_000) throw new Error('Choose a file smaller than 1 MB')
      change(await file.text())
      setOrigin(null)
      setSourceIndex(0)
    })
  const openLink = (target: string) =>
    void action(async () => {
      const result = await packsApi.fromLink(target)
      if (result.kind === 'repo') {
        setRepo(result)
        return
      }
      change(result.document)
      setOrigin(result.url)
      setRepo(null)
      setLinkOpen(false)
      setLink('')
      setSourceIndex(0)
    })
  let draft: SourcePack | null = null
  try {
    draft = document ? JSON.parse(document) : null
  } catch {
    /* YAML and unfinished edits are validated on the server. */
  }
  if (
    !draft ||
    !Array.isArray(draft.sources) ||
    !draft.sources.every(
      (value) =>
        value &&
        typeof value === 'object' &&
        value.adapter &&
        ['builtin', 'html', 'json'].includes(value.adapter.type) &&
        (value.adapter.type === 'builtin' || (value.adapter.search && value.adapter.fields)),
    )
  )
    draft = null
  const source = draft?.sources?.[sourceIndex]
  const updatePack = (fields: Partial<SourcePack>) => {
    if (draft) change(JSON.stringify({ ...draft, ...fields }, null, 2))
  }
  const demoSource = bundled.data
    ?.find((pack) => pack.id === DEMO_PACK_ID)
    ?.sources.find((value) => value.adapter.type === 'html')
  const startFromDemo = () => {
    if (!draft || !demoSource) return
    updatePack({
      sources: draft.sources.map((value, index) =>
        index === sourceIndex ? structuredClone(demoSource) : value,
      ),
    })
    setItems(null)
  }
  const duplicateSource = () => {
    if (!draft || !source) return
    const copy = { ...structuredClone(source), id: '', name: '' }
    updatePack({ sources: [...draft.sources, copy] })
    setSourceIndex(draft.sources.length)
    setItems(null)
  }
  const updateSource = (next: PackSource) => {
    if (draft)
      change(
        JSON.stringify(
          {
            ...draft,
            sources: draft.sources.map((value, index) => (index === sourceIndex ? next : value)),
          },
          null,
          2,
        ),
      )
  }
  const install = useMutation({
    mutationFn: (pack: SourcePack) => packsApi.install(pack, 'keep', false),
    onSuccess: (_result, pack) => {
      refresh()
      toast(`${pack.name} installed. Its stores start switched off; turn on the ones you want below.`)
    },
  })

  return (
    <section
      className={cn(
        'surface mb-6 space-y-5 p-4 sm:p-5',
        dragging && 'outline-2 outline-dashed outline-offset-2 outline-[var(--accent)]',
      )}
      aria-labelledby="packs-title"
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes('Files')) return
        event.preventDefault()
        setDragging(true)
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false)
      }}
      onDrop={(event) => {
        event.preventDefault()
        setDragging(false)
        const file = event.dataTransfer.files[0]
        if (file) importFile(file)
      }}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="packs-title" className="text-lg font-semibold">
            Source packs
          </h2>
          <p className="mt-1 text-sm muted">
            Install shared stores, or create rules for merchants in your country. You can also drop a pack
            file here.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => edit(newPack())}>
            <Plus size={14} /> Add a source
          </Button>
          <Button
            aria-expanded={linkOpen}
            onClick={() => {
              setLinkOpen(!linkOpen)
              setRepo(null)
            }}
          >
            <Link2 size={14} /> Add from link
          </Button>
          <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-[var(--border)] px-3 py-2 text-sm focus-within:ring-2 focus-within:ring-[var(--accent)]">
            <Upload size={14} /> Import file
            <input
              className="sr-only"
              type="file"
              accept=".json,.yaml,.yml"
              aria-label="Import source pack"
              onChange={(event) => {
                const file = event.target.files?.[0]
                if (file) importFile(file)
                event.target.value = ''
              }}
            />
          </label>
        </div>
      </div>
      {linkOpen && (
        <form
          className="space-y-3 rounded-lg border border-[var(--border)] p-3"
          aria-label="Add a pack from a link"
          onSubmit={(event) => {
            event.preventDefault()
            if (link.trim()) openLink(link.trim())
          }}
        >
          <label className="block text-sm">
            Pack file or GitHub repository
            <Input
              className="mt-1"
              type="url"
              required
              value={link}
              placeholder="https://github.com/owner/repo"
              onChange={(event) => {
                setLink(event.target.value)
                setRepo(null)
              }}
            />
          </label>
          <p className="text-xs faint">
            Packs added from a link can be refreshed later, and Dropkeep checks them for updates once a day.
          </p>
          <Button type="submit" variant="primary" loading={busy && !repo}>
            Fetch pack
          </Button>
          {repo && (
            <div className="space-y-2" aria-label={`Packs in ${repo.repo}`}>
              <p className="text-sm font-medium">Packs in {repo.repo}</p>
              <ul className="divide-y divide-[var(--border)] rounded-lg border border-[var(--border)]">
                {repo.packs.map((entry) => (
                  <li key={entry.url} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
                    <span className="truncate">{entry.name}</span>
                    <Button type="button" size="sm" disabled={busy} onClick={() => openLink(entry.url)}>
                      Review
                    </Button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </form>
      )}
      {(bundled.error || install.error) && <ErrorNote error={bundled.error || install.error} />}
      <div className="grid gap-3 md:grid-cols-2">
        {bundled.data?.map((pack) => {
          const isInstalled = installed.data?.some(({ document: item }) => item.id === pack.id)
          return (
            <article
              key={pack.id}
              aria-label={pack.name}
              className="flex flex-col rounded-lg border border-[var(--border)] p-3"
            >
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="font-medium">{pack.name}</h3>
                {pack.id === DEMO_PACK_ID && <Badge tone="accent">Good for a first try</Badge>}
              </div>
              <p className="mt-1 text-xs faint">
                {pack.sources.length} {pack.sources.length === 1 ? 'store' : 'stores'}
                {packCountries(pack) && ` · ${packCountries(pack)}`}
              </p>
              <p className="my-2 flex-1 text-xs muted">{pack.description}</p>
              <div className="flex flex-wrap gap-2">
                <Button
                  size="sm"
                  variant="primary"
                  disabled={isInstalled || install.isPending}
                  loading={install.isPending && install.variables?.id === pack.id}
                  onClick={() => install.mutate(pack)}
                >
                  {isInstalled ? 'Installed' : 'Install'}
                </Button>
                <Button size="sm" onClick={() => edit(pack)}>
                  Choose sources ({pack.sources.length})
                </Button>
              </div>
            </article>
          )
        })}
      </div>
      <InstalledPacks onEdit={edit} />
      {document !== null && (
        <div className="space-y-4 border-t border-[var(--border)] pt-4">
          <div className="flex items-center justify-between">
            <h3 className="font-medium">Configure source pack</h3>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setDocument(null)
                setPreview(null)
                setError('')
              }}
            >
              Close editor
            </Button>
          </div>
          {draft && <PackDetails pack={draft} update={updatePack} />}
          {!!draft?.sources?.length && (
            <div className="flex flex-wrap gap-2">
              <Select
                aria-label="Source to edit"
                className="min-w-0 flex-1"
                value={sourceIndex}
                onChange={(e) => {
                  setSourceIndex(Number(e.target.value))
                  setItems(null)
                }}
              >
                {draft.sources.map((value, index) => (
                  <option key={index} value={index}>
                    {value.name || 'New store (name it below)'}
                  </option>
                ))}
              </Select>
              {source && source.adapter.type !== 'builtin' && demoSource && (
                <Button
                  onClick={startFromDemo}
                  title="Replace this store's fields with a working example you can study and adapt"
                >
                  Start from the demo store
                </Button>
              )}
              {source && source.adapter.type !== 'builtin' && (
                <Button
                  onClick={duplicateSource}
                  title="Copy these rules into a new store, for example the same shop in another country"
                >
                  <Copy size={14} /> Duplicate store
                </Button>
              )}
            </div>
          )}
          {source && <SourceFields source={source} update={updateSource} />}
          <details open={!draft}>
            <summary className="cursor-pointer text-sm font-medium">Advanced JSON / YAML rules</summary>
            <label className="mt-2 block">
              <span className="sr-only">Source pack document</span>
              <textarea
                className="min-h-64 w-full rounded-lg border border-[var(--border)] bg-[var(--bg)] p-3 font-mono text-xs"
                value={document}
                onChange={(e) => change(e.target.value)}
                spellCheck={false}
              />
            </label>
          </details>
          {source && source.adapter.type !== 'builtin' && (
            <div className="space-y-3 rounded-lg border border-[var(--border)] p-3">
              <p className="text-sm font-medium">Test extraction before saving</p>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="text-xs muted">
                  Search query
                  <Input value={query} onChange={(e) => setQuery(e.target.value)} />
                </label>
                <label className="text-xs muted">
                  Or a product URL
                  <Input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…" />
                </label>
              </div>
              <Button
                size="sm"
                loading={busy}
                disabled={missingRequired(source).length > 0}
                onClick={() =>
                  action(async () => {
                    const result = await packsApi.test(source, query, url)
                    setItems(result.items)
                    setDiagnostics(result.diagnostics ?? null)
                  })
                }
              >
                Preview products
              </Button>
              {missingRequired(source).length > 0 && (
                <p className="text-xs muted">Still needed: {missingRequired(source).join(', ')}.</p>
              )}
              {items && (
                <div role="status" className="space-y-2">
                  {items.length === 0 ? (
                    <EmptyPreview diagnostics={diagnostics} isJson={source.adapter.type === 'json'} />
                  ) : (
                    items.map((item, i) => (
                      <div key={i} className="flex justify-between gap-3 text-sm">
                        <span>{item.title}</span>
                        <span className="shrink-0">
                          {item.price ?? 'No price'} {item.currency}
                        </span>
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>
          )}
          <Button
            loading={busy}
            onClick={() =>
              action(async () => {
                const result = await packsApi.preview(document)
                setPreview(result)
                setSelected(result.sources.map((value) => value.id))
              })
            }
          >
            Validate and review import
          </Button>
          {preview && (
            <div className="space-y-3" aria-label="Import preview">
              <p className="text-sm font-medium">{preview.pack.name} · choose sources to install</p>
              <PackOrigin pack={preview.pack} />
              <div className="max-h-64 space-y-2 overflow-auto rounded-lg border border-[var(--border)] p-3">
                {preview.sources.map((value) => (
                  <label key={value.id} className="flex items-center gap-3 text-sm">
                    <input
                      type="checkbox"
                      checked={selected.includes(value.id)}
                      onChange={(e) =>
                        setSelected(
                          e.target.checked
                            ? [...selected, value.id]
                            : selected.filter((id) => id !== value.id),
                        )
                      }
                    />
                    <span className="flex-1">
                      {value.name} · {value.country}
                    </span>
                    <span className="faint">{value.state}</span>
                  </label>
                ))}
              </div>
              {preview.sources.some((value) => value.state === 'conflict') && (
                <label className="block text-sm">
                  Existing rules differ
                  <Select value={conflicts} onChange={(e) => setConflicts(e.target.value)}>
                    <option value="keep">Keep existing rules</option>
                    <option value="replace">Replace with these rules</option>
                  </Select>
                </label>
              )}
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={activate} onChange={(e) => setActivate(e.target.checked)} />
                Enable newly added sources (account-dependent sources remain off)
              </label>
              <Button
                variant="primary"
                loading={busy}
                disabled={!selected.length}
                onClick={() =>
                  action(async () => {
                    await packsApi.install(
                      {
                        ...preview.pack,
                        sources: preview.pack.sources.filter((value) => selected.includes(value.id)),
                      },
                      conflicts,
                      activate,
                      origin
                        ? { url: origin, known: preview.pack.sources.map((value) => value.id) }
                        : undefined,
                    )
                    refresh()
                    setDocument(null)
                    setPreview(null)
                    setOrigin(null)
                    toast('Source pack installed')
                  })
                }
              >
                Install selected sources
              </Button>
            </div>
          )}
        </div>
      )}
      {error && <ProblemList error={error} />}
    </section>
  )
}

function PackDetails({ pack, update }: { pack: SourcePack; update: (fields: Partial<SourcePack>) => void }) {
  return (
    <fieldset className="grid gap-3 rounded-lg border border-[var(--border)] p-3 sm:grid-cols-2">
      <legend className="px-1 text-sm font-medium">About this pack</legend>
      <label className="space-y-1 text-xs muted">
        <span>Pack name</span>
        <Input value={pack.name} onChange={(e) => update({ name: e.target.value })} />
      </label>
      <label className="space-y-1 text-xs muted">
        <span>Maintainer (shown to people who import it)</span>
        <Input value={pack.maintainer ?? ''} onChange={(e) => update({ maintainer: e.target.value })} />
      </label>
      <label className="space-y-1 text-xs muted">
        <span>Homepage (https://)</span>
        <Input
          value={pack.homepage ?? ''}
          onChange={(e) => update({ homepage: e.target.value })}
          placeholder="https://"
        />
      </label>
      <label className="space-y-1 text-xs muted">
        <span>Countries, comma-separated (leave empty to use the stores&apos; countries)</span>
        <Input
          value={(pack.countries ?? []).join(', ')}
          onChange={(e) =>
            update({
              countries: e.target.value
                .split(',')
                .map((value) => value.trim().toUpperCase())
                .filter(Boolean),
            })
          }
          placeholder="DE, AT"
        />
      </label>
    </fieldset>
  )
}

function PackOrigin({ pack }: { pack: SourcePack }) {
  const countries = pack.countries?.length ? pack.countries.join(', ') : packCountries(pack)
  const details = [
    pack.maintainer && `Made by ${pack.maintainer}`,
    countries && `Countries: ${countries}`,
    pack.license && `License: ${pack.license}`,
  ].filter(Boolean)
  return (
    <div className="space-y-1 text-xs muted">
      {pack.description && <p>{pack.description}</p>}
      {!!details.length && <p>{details.join(' · ')}</p>}
      {pack.homepage && (
        <a className="underline" href={pack.homepage} target="_blank" rel="noopener noreferrer">
          {pack.homepage}
        </a>
      )}
    </div>
  )
}

function ProblemList({ error }: { error: string }) {
  const { message, problems } = readableProblems(error)
  return (
    <div role="alert" className="text-sm text-[var(--color-up)]">
      <p>{message}</p>
      {!!problems.length && (
        <ul className="mt-1 list-disc space-y-0.5 pl-5">
          {problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
    </div>
  )
}

function EmptyPreview({ diagnostics, isJson }: { diagnostics: PreviewDiagnostics | null; isJson: boolean }) {
  if (!diagnostics)
    return <p className="text-sm muted">No products matched. Check the selectors or JSON paths.</p>
  const loaded = diagnostics.status !== null && diagnostics.status < 400
  const box = isJson ? 'items path' : 'product box selector'
  return (
    <div className="space-y-1 text-sm">
      <p className="font-medium">No products found. What the preview saw:</p>
      <ul className="list-disc space-y-0.5 pl-5 muted">
        <li>
          {loaded
            ? `The page loaded (HTTP ${diagnostics.status}).`
            : `The page did not load (HTTP ${diagnostics.status ?? 'no answer'}). Check the search address.`}
        </li>
        {loaded && (
          <li>
            {diagnostics.cards_matched
              ? `The ${box} matched ${diagnostics.cards_matched} products.`
              : `The ${box} matched nothing on the page. Check it in your browser's Inspect tool.`}
          </li>
        )}
        {loaded && diagnostics.cards_matched > 0 && !!diagnostics.empty_fields.length && (
          <li>Empty in the first product: {diagnostics.empty_fields.join(', ')}. Check those selectors.</li>
        )}
      </ul>
    </div>
  )
}
