import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, Trash2 } from 'lucide-react'
import { Button, Checkbox, ErrorNote, Modal, useToast } from './ui'
import { packsApi } from '@/lib/packs'
import type { RemovedSource, SourcePack } from '@/lib/packs'
import { downloadFile } from '@/lib/download'

/** File name used for every exported pack, so shared files are recognisable. */
export const exportFileName = (packId: string) => `${packId}.pricewatch.json`

type PendingRemoval = { pack: SourcePack; sourceId?: string; name: string }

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
      {installed.data.map(({ document: pack, can_rollback }) => {
        const chosen = selected[pack.id] ?? []
        return (
          <article key={pack.id} aria-label={`Installed pack ${pack.name}`} className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <strong className="text-sm">{pack.name}</strong>
                <p className="text-xs faint">
                  {pack.id} · {pack.version} · {pack.sources.length} sources
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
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
