import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, RefreshCw, Trash2 } from 'lucide-react'
import { Badge, Button, Checkbox, ErrorNote, Modal, Skeleton, useToast } from './ui'
import { packsApi } from '@/lib/packs'
import type { PackOrigin, RefreshPlan, RemovedSource, SourcePack } from '@/lib/packs'
import { downloadFile } from '@/lib/download'

/** File name used for every exported pack, so shared files are recognisable. */
export const exportFileName = (packId: string) => `${packId}.dropkeep.json`

type PendingRemoval = { pack: SourcePack; sourceId?: string; name: string }

/** "github.com/owner/repo/…/file.json" without the scheme, for a compact origin line. */
const shortLink = (url: string) =>
  url.replace(/^https:\/\//, '').replace(/^raw\.githubusercontent\.com\//, 'github.com/')

function updateSummary(update: NonNullable<PackOrigin['update']>): string {
  const parts = [
    update.updated && `${update.updated} updated`,
    update.added && `${update.added} new`,
    update.dropped && `${update.dropped} dropped`,
  ].filter(Boolean)
  return parts.length ? parts.join(', ') : 'details changed'
}

const REMOVAL_EXPLANATION =
  'Stores with saved price history are switched off and kept. Stores without history are deleted.'

function removalSummary(results: RemovedSource[]): string {
  const kept = results.filter((result) => !result.removed).length
  if (!kept) return 'Removed.'
  return `Removed. ${kept} ${kept === 1 ? 'store has' : 'stores have'} price history and ${kept === 1 ? 'was' : 'were'} switched off instead.`
}

/** Installed packs with export, selective export, restore, disable and removal. */
export function InstalledPacks({ onEdit }: { onEdit: (pack: SourcePack) => void }) {
  const client = useQueryClient()
  const toast = useToast()
  const installed = useQuery({ queryKey: ['source-packs'], queryFn: packsApi.installed })
  const [selected, setSelected] = useState<Record<string, string[]>>({})
  const [pending, setPending] = useState<PendingRemoval | null>(null)
  const [refreshing, setRefreshing] = useState<SourcePack | null>(null)
  const refresh = () => {
    client.invalidateQueries({ queryKey: ['source-packs'] })
    client.invalidateQueries({ queryKey: ['sources-health'] })
    client.invalidateQueries({ queryKey: ['sources'] })
  }
  const maintenance = useMutation({
    mutationFn: ({ id, operation }: { id: string; operation: 'rollback' | 'disable' }) =>
      packsApi[operation](id),
    onSuccess: () => {
      refresh()
      toast('Source pack updated')
    },
  })
  const exportSelected = useMutation({
    mutationFn: ({ pack, ids }: { pack: SourcePack; ids: string[] }) => packsApi.exportPack(pack.id, ids),
    onSuccess: (document) => downloadFile(JSON.stringify(document, null, 2), exportFileName(document.id)),
  })
  const remove = useMutation({
    mutationFn: async ({ pack, sourceId }: PendingRemoval) =>
      sourceId
        ? [await packsApi.removeSource(pack.id, sourceId)]
        : (await packsApi.removePack(pack.id)).sources,
    onSuccess: (results) => {
      refresh()
      setPending(null)
      setSelected({})
      toast(removalSummary(results))
    },
  })
  const toggle = (packId: string, sourceId: string, checked: boolean) =>
    setSelected((current) => {
      const ids = current[packId] ?? []
      return {
        ...current,
        [packId]: checked ? [...ids, sourceId] : ids.filter((id) => id !== sourceId),
      }
    })

  if (installed.error) return <ErrorNote error={installed.error} />
  if (!installed.data?.length) return null
  const error = maintenance.error || exportSelected.error

  return (
    <div className="space-y-4 border-t border-[var(--border)] pt-4">
      <h3 className="text-sm font-medium">Installed packs</h3>
      {error && <ErrorNote error={error} />}
      {installed.data.map(({ document: pack, can_rollback, origin }) => {
        const chosen = selected[pack.id] ?? []
        const dropped = new Set(origin?.dropped ?? [])
        return (
          <article key={pack.id} aria-label={`Installed pack ${pack.name}`} className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <strong className="text-sm">{pack.name}</strong>
                <p className="text-xs faint">
                  {pack.id} · {pack.version} · {pack.sources.length} sources
                </p>
                {origin && (
                  <p className="mt-1 flex flex-wrap items-center gap-2 text-xs muted">
                    <a
                      href={origin.url}
                      target="_blank"
                      rel="noreferrer"
                      className="truncate underline-offset-2 hover:underline"
                    >
                      From {shortLink(origin.url)}
                    </a>
                    {origin.update && (
                      <Badge tone="warn">
                        Update available: {origin.update.version}, {updateSummary(origin.update)}
                      </Badge>
                    )}
                  </p>
                )}
                {origin?.check_error && (
                  <p className="mt-1 text-xs text-[var(--bad)]">
                    Last update check failed: {origin.check_error}
                  </p>
                )}
              </div>
              <div className="flex flex-wrap gap-2">
                {origin && (
                  <Button
                    size="sm"
                    variant={origin.update ? 'primary' : 'secondary'}
                    onClick={() => setRefreshing(pack)}
                  >
                    <RefreshCw size={13} /> Refresh
                  </Button>
                )}
                <Button size="sm" onClick={() => onEdit(pack)}>
                  Edit rules
                </Button>
                <Button
                  size="sm"
                  onClick={() => downloadFile(JSON.stringify(pack, null, 2), exportFileName(pack.id))}
                >
                  <Download size={13} /> Export
                </Button>
                <Button
                  size="sm"
                  disabled={!chosen.length}
                  title={chosen.length ? undefined : 'Tick the stores to export first'}
                  loading={exportSelected.isPending && exportSelected.variables?.pack.id === pack.id}
                  onClick={() => exportSelected.mutate({ pack, ids: chosen })}
                >
                  <Download size={13} /> Export selected
                </Button>
                {can_rollback && (
                  <Button
                    size="sm"
                    disabled={maintenance.isPending}
                    onClick={() => maintenance.mutate({ id: pack.id, operation: 'rollback' })}
                  >
                    Restore previous rules
                  </Button>
                )}
                <Button
                  size="sm"
                  disabled={maintenance.isPending}
                  onClick={() => maintenance.mutate({ id: pack.id, operation: 'disable' })}
                >
                  Disable pack
                </Button>
                <Button size="sm" variant="danger" onClick={() => setPending({ pack, name: pack.name })}>
                  <Trash2 size={13} /> Remove pack
                </Button>
              </div>
            </div>
            <ul className="space-y-1 rounded-lg border border-[var(--border)] p-2">
              {pack.sources.map((source) => (
                <li key={source.id} className="flex items-center justify-between gap-3">
                  <Checkbox
                    checked={chosen.includes(source.id)}
                    onChange={(checked) => toggle(pack.id, source.id, checked)}
                    label={`${source.name}${source.country ? ` · ${source.country}` : ''}`}
                  />
                  {dropped.has(source.id) && (
                    <span
                      className="ml-auto text-xs faint"
                      title="Kept on your instance; refreshes no longer update it"
                    >
                      No longer in the pack
                    </span>
                  )}
                  {pack.sources.length > 1 && (
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={`Remove ${source.name}`}
                      onClick={() => setPending({ pack, sourceId: source.id, name: source.name })}
                    >
                      <Trash2 size={13} />
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </article>
        )
      })}
      {refreshing && (
        <RefreshDialog
          pack={refreshing}
          onClose={() => setRefreshing(null)}
          onApplied={(plan) => {
            refresh()
            setRefreshing(null)
            toast(`${plan.name} updated to ${plan.to_version}`)
          }}
        />
      )}
      <Modal
        open={pending !== null}
        onClose={() => setPending(null)}
        title={`Remove ${pending?.name ?? ''}?`}
      >
        <div className="space-y-4 p-5">
          <p className="text-sm">{REMOVAL_EXPLANATION}</p>
          <p className="text-sm muted">Watches and price history are never deleted by this.</p>
          {remove.error && <ErrorNote error={remove.error} />}
          <div className="flex justify-end gap-2">
            <Button onClick={() => setPending(null)}>Cancel</Button>
            <Button
              variant="danger"
              loading={remove.isPending}
              onClick={() => pending && remove.mutate(pending)}
            >
              Remove
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}

function SourceNames({
  title,
  sources,
  note,
}: {
  title: string
  sources: RefreshPlan['added']
  note: string
}) {
  if (!sources.length) return null
  return (
    <div>
      <p className="text-sm font-medium">
        {title} ({sources.length})
      </p>
      <p className="text-xs faint">{note}</p>
      <p className="mt-1 text-sm">{sources.map((source) => source.name).join(', ')}</p>
    </div>
  )
}

/** Fetch the pack from its link, show what would change, and apply it on request. */
function RefreshDialog({
  pack,
  onClose,
  onApplied,
}: {
  pack: SourcePack
  onClose: () => void
  onApplied: (plan: RefreshPlan) => void
}) {
  const preview = useQuery({
    queryKey: ['pack-refresh', pack.id],
    queryFn: () => packsApi.refreshPreview(pack.id),
    gcTime: 0,
    retry: false,
  })
  const apply = useMutation({
    mutationFn: () => packsApi.applyRefresh(pack.id, preview.data!.document),
    onSuccess: onApplied,
  })
  const plan = preview.data?.plan
  return (
    <Modal open onClose={onClose} title={`Refresh ${pack.name}`}>
      <div className="space-y-4 p-5">
        {preview.isPending ? (
          <Skeleton className="h-24" />
        ) : preview.error ? (
          <ErrorNote error={preview.error} />
        ) : plan && !plan.changed ? (
          <p className="text-sm">Already up to date with its link (version {plan.to_version}).</p>
        ) : (
          plan && (
            <>
              <p className="text-sm">
                Version {plan.from_version} to {plan.to_version}.
              </p>
              <SourceNames
                title="Updated"
                sources={plan.updated}
                note="These stores get the pack's new rules."
              />
              <SourceNames
                title="New in the pack"
                sources={plan.added}
                note="Added switched off. Turn on the ones you want."
              />
              <SourceNames
                title="No longer in the pack"
                sources={plan.dropped}
                note="Kept on your instance with their history; refreshes stop updating them."
              />
              <p className="text-xs faint">Restore previous rules undoes this.</p>
            </>
          )
        )}
        {apply.error && <ErrorNote error={apply.error} />}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>{plan?.changed ? 'Cancel' : 'Close'}</Button>
          {plan?.changed && (
            <Button variant="primary" loading={apply.isPending} onClick={() => apply.mutate()}>
              Apply update
            </Button>
          )}
        </div>
      </div>
    </Modal>
  )
}
