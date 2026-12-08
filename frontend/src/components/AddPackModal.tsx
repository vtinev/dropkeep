import { useState } from 'react'
import { ArrowLeft, FileUp, Link2, Package } from 'lucide-react'
import { Badge, Button, Checkbox, Input, Modal, Select } from './ui'
import { packsApi } from '@/lib/packs'
import type { LinkResult, PackPreview, SourcePack } from '@/lib/packs'
import { readableProblems } from './watchParts'

export const DEMO_PACK_ID = 'demo.books'

export const packCountries = (pack: SourcePack) =>
  [...new Set(pack.sources.map((source) => source.country).filter(Boolean))].sort().join(', ')

const STATE_LABELS: Record<string, string> = {
  added: 'New',
  unchanged: 'Installed',
  conflict: 'Rules differ',
}

/** A file dropped on the Source packs panel, to open straight at its review. */
export type DroppedFile = { file: File; key: number }

export function ProblemList({ error }: { error: string }) {
  const { message, problems } = readableProblems(error)
  return (
    <div role="alert" className="text-sm text-[var(--bad)]">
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

/**
 * Add a source pack in two steps: choose where it comes from (a link, a file or a pack
 * included with Dropkeep), then review its stores and install the ones you want.
 */
export function AddPackModal({
  open,
  onClose,
  bundled,
  installedIds,
  dropped,
  onInstalled,
  onEditRules,
}: {
  open: boolean
  onClose: () => void
  bundled: SourcePack[]
  installedIds: Set<string>
  dropped: DroppedFile | null
  onInstalled: (name: string) => void
  onEditRules: (document: string, origin: string | null) => void
}) {
  const [link, setLink] = useState('')
  const [repo, setRepo] = useState<Extract<LinkResult, { kind: 'repo' }> | null>(null)
  const [document, setDocument] = useState<string | null>(null)
  const [origin, setOrigin] = useState<string | null>(null)
  const [preview, setPreview] = useState<PackPreview | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [conflicts, setConflicts] = useState('keep')
  const [activate, setActivate] = useState(false)
  const [error, setError] = useState('')
  /** What is in progress: 'link', 'review', 'install', a repo file URL or `install:<pack id>`. */
  const [busy, setBusy] = useState<string | null>(null)
  const [seenDrop, setSeenDrop] = useState<number | null>(null)

  const reset = () => {
    setLink('')
    setRepo(null)
    setDocument(null)
    setOrigin(null)
    setPreview(null)
    setSelected([])
    setConflicts('keep')
    setActivate(false)
    setError('')
  }
  const close = () => {
    reset()
    onClose()
  }
  const run = async (task: string, work: () => Promise<void>) => {
    setBusy(task)
    setError('')
    try {
      await work()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      setBusy(null)
    }
  }
  /** Validate a pack document and move to the review step. */
  const review = async (text: string, from: string | null) => {
    setDocument(text)
    setOrigin(from)
    const result = await packsApi.preview(text)
    setPreview(result)
    setSelected(result.sources.filter((value) => value.state !== 'unchanged').map((value) => value.id))
    setConflicts('keep')
  }
  const readFile = (file: File) =>
    void run('review', async () => {
      if (file.size > 1_000_000) throw new Error('Choose a file smaller than 1 MB')
      await review(await file.text(), null)
    })
  // A file dropped on the panel opens this dialog straight at its review.
  if (open && dropped && dropped.key !== seenDrop) {
    setSeenDrop(dropped.key)
    queueMicrotask(() => readFile(dropped.file))
  }
  const fetchLink = (target: string, task: string) =>
    void run(task, async () => {
      const result = await packsApi.fromLink(target)
      if (result.kind === 'repo') setRepo(result)
      else await review(result.document, result.url)
    })
  const install = (pack: SourcePack, chosen: string[], task: string) =>
    void run(task, async () => {
      await packsApi.install(
        { ...pack, sources: pack.sources.filter((value) => chosen.includes(value.id)) },
        conflicts,
        activate,
        origin ? { url: origin, known: pack.sources.map((value) => value.id) } : undefined,
      )
      onInstalled(pack.name)
      close()
    })

  const pack = preview?.pack
  const allSelected = !!preview && selected.length === preview.sources.length
  return (
    <Modal open={open} onClose={close} title={pack ? `Review ${pack.name}` : 'Add a source pack'} wide>
      {!preview || !pack ? (
        <div className="space-y-6">
          <section aria-labelledby="pack-link" className="space-y-2">
            <h3 id="pack-link" className="flex items-center gap-2 text-sm font-medium">
              <Link2 size={15} /> From a link
            </h3>
            <form
              className="flex flex-wrap gap-2"
              onSubmit={(event) => {
                event.preventDefault()
                if (link.trim()) fetchLink(link.trim(), 'link')
              }}
            >
              <Input
                className="min-w-0 flex-1"
                type="url"
                required
                aria-label="Pack file or GitHub repository"
                placeholder="https://github.com/owner/repo"
                value={link}
                onChange={(event) => {
                  setLink(event.target.value)
                  setRepo(null)
                }}
              />
              <Button type="submit" variant="primary" loading={busy === 'link'}>
                Fetch pack
              </Button>
            </form>
            <p className="text-xs faint">
              A GitHub repository or a link to one pack file. Packs added from a link can be refreshed later,
              and Dropkeep checks them for updates once a day.
            </p>
            {repo && (
              <ul
                aria-label={`Packs in ${repo.repo}`}
                className="divide-y divide-[var(--border)] rounded-lg border border-[var(--border)]"
              >
                {repo.packs.map((entry) => (
                  <li key={entry.url} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
                    <span className="truncate">{entry.name}</span>
                    <Button
                      size="sm"
                      disabled={!!busy && busy !== entry.url}
                      loading={busy === entry.url}
                      onClick={() => fetchLink(entry.url, entry.url)}
                    >
                      Review
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section aria-labelledby="pack-file" className="space-y-2">
            <h3 id="pack-file" className="flex items-center gap-2 text-sm font-medium">
              <FileUp size={15} /> From a file
            </h3>
            <label className="inline-flex cursor-pointer items-center gap-2 rounded-[var(--radius-control)] border border-[var(--border)] px-3 py-2 text-sm focus-within:ring-2 focus-within:ring-[var(--accent)]">
              Choose a .dropkeep.json file
              <input
                className="sr-only"
                type="file"
                accept=".json,.yaml,.yml"
                aria-label="Import source pack"
                onChange={(event) => {
                  const file = event.target.files?.[0]
                  if (file) readFile(file)
                  event.target.value = ''
                }}
              />
            </label>
            <p className="text-xs faint">You can also drop a pack file on the Source packs panel.</p>
          </section>

          {!!bundled.length && (
            <section aria-labelledby="pack-bundled" className="space-y-2">
              <h3 id="pack-bundled" className="flex items-center gap-2 text-sm font-medium">
                <Package size={15} /> Included with Dropkeep
              </h3>
              <ul className="divide-y divide-[var(--border)] rounded-lg border border-[var(--border)]">
                {bundled.map((item) => {
                  const isInstalled = installedIds.has(item.id)
                  return (
                    <li key={item.id}>
                      <article aria-label={item.name} className="flex flex-wrap items-start gap-3 px-3 py-3">
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <h4 className="text-sm font-medium">{item.name}</h4>
                            {item.id === DEMO_PACK_ID && <Badge tone="accent">Good for a first try</Badge>}
                          </div>
                          <p className="mt-0.5 text-xs faint">
                            {item.sources.length} {item.sources.length === 1 ? 'store' : 'stores'}
                            {packCountries(item) && `, ${packCountries(item)}`}
                          </p>
                          {item.description && <p className="mt-1 text-xs muted">{item.description}</p>}
                        </div>
                        <div className="flex gap-2">
                          <Button
                            size="sm"
                            variant="primary"
                            disabled={isInstalled || !!busy}
                            loading={busy === `install:${item.id}`}
                            onClick={() =>
                              install(
                                item,
                                item.sources.map((value) => value.id),
                                `install:${item.id}`,
                              )
                            }
                          >
                            {isInstalled ? 'Installed' : 'Install'}
                          </Button>
                          <Button
                            size="sm"
                            disabled={!!busy}
                            onClick={() => void run('review', () => review(JSON.stringify(item), null))}
                          >
                            Choose stores
                          </Button>
                        </div>
                      </article>
                    </li>
                  )
                })}
              </ul>
            </section>
          )}
          {busy === 'review' && <p className="text-sm faint">Checking the pack…</p>}
          {error && <ProblemList error={error} />}
        </div>
      ) : (
        <div className="space-y-5">
          <div className="space-y-1">
            <p className="text-sm">
              <strong className="font-medium">{pack.name}</strong>
              <span className="faint">
                {' '}
                {pack.version}, {pack.sources.length} {pack.sources.length === 1 ? 'store' : 'stores'}
                {packCountries(pack) && `, ${packCountries(pack)}`}
              </span>
            </p>
            {pack.description && <p className="text-sm muted">{pack.description}</p>}
            <p className="text-xs faint">
              {[
                pack.maintainer && `Maintained by ${pack.maintainer}`,
                pack.license && `${pack.license} licence`,
                origin && `From ${origin.replace(/^https:\/\//, '')}`,
              ]
                .filter(Boolean)
                .join(', ')}
            </p>
          </div>

          <fieldset className="space-y-2">
            <div className="flex items-center justify-between gap-3">
              <legend className="text-sm font-medium">
                Stores to install ({selected.length} of {preview.sources.length})
              </legend>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setSelected(allSelected ? [] : preview.sources.map((value) => value.id))}
              >
                {allSelected ? 'Select none' : 'Select all'}
              </Button>
            </div>
            <ul className="max-h-72 divide-y divide-[var(--border)] overflow-auto rounded-lg border border-[var(--border)]">
              {preview.sources.map((value) => (
                <li key={value.id} className="flex items-center justify-between gap-3 px-3 py-2">
                  <Checkbox
                    checked={selected.includes(value.id)}
                    onChange={(checked) =>
                      setSelected(
                        checked ? [...selected, value.id] : selected.filter((id) => id !== value.id),
                      )
                    }
                    label={`${value.name}${value.country ? `, ${value.country}` : ''}`}
                  />
                  <span className="text-xs faint">{STATE_LABELS[value.state] ?? value.state}</span>
                </li>
              ))}
            </ul>
          </fieldset>

          {preview.sources.some((value) => value.state === 'conflict') && (
            <label className="block space-y-1 text-sm">
              <span>Some stores are installed with different rules</span>
              <Select value={conflicts} onChange={(event) => setConflicts(event.target.value)}>
                <option value="keep">Keep my rules</option>
                <option value="replace">Use the pack&apos;s rules</option>
              </Select>
            </label>
          )}
          <Checkbox
            checked={activate}
            onChange={setActivate}
            label="Switch on the new stores now (stores that need an account stay off)"
          />
          {error && <ProblemList error={error} />}
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border)] pt-4">
            <Button
              variant="ghost"
              onClick={() => {
                setPreview(null)
                setError('')
              }}
            >
              <ArrowLeft size={14} /> Back
            </Button>
            <div className="flex flex-wrap gap-2">
              <Button
                title="Open the pack in the rules editor, to change selectors before installing"
                onClick={() => {
                  if (document) onEditRules(document, origin)
                  close()
                }}
              >
                Edit rules first
              </Button>
              <Button
                variant="primary"
                disabled={!selected.length}
                loading={busy === 'install'}
                onClick={() => install(pack, selected, 'install')}
              >
                Install {selected.length} {selected.length === 1 ? 'store' : 'stores'}
              </Button>
            </div>
          </div>
        </div>
      )}
    </Modal>
  )
}
