import { useMutation } from '@tanstack/react-query'
import { Database, Download, RefreshCw } from 'lucide-react'
import { Button, useToast } from '@/components/ui'
import { api } from '@/lib/api'

/** Backup, reindexing and housekeeping on demand. */
export function MaintenanceSettings() {
  const toast = useToast()
  const backup = useMutation({
    mutationFn: api.backup,
    onSuccess: (data) =>
      toast(data.backup ? 'Database backup created' : 'Backups are only available with SQLite'),
    onError: (error) => toast(error.message, 'error'),
  })
  const reindex = useMutation({
    mutationFn: api.reindex,
    onSuccess: (data) => toast(`Reindexed ${data.updated} records`),
    onError: (error) => toast(error.message, 'error'),
  })
  const housekeeping = useMutation({
    mutationFn: api.housekeeping,
    onSuccess: () => toast('Housekeeping completed'),
    onError: (error) => toast(error.message, 'error'),
  })
  return (
    <section className="p-5">
      <h3 className="mb-1 flex items-center gap-2 text-base font-medium">
        <Database size={17} /> Maintenance
      </h3>
      <p className="mb-4 text-sm muted">
        Create a consistent backup, refresh AI matching data, or run cleanup now.
      </p>
      <div className="grid gap-2 sm:grid-cols-3">
        <Button loading={backup.isPending} onClick={() => backup.mutate()}>
          <Download size={14} /> Backup
        </Button>
        <Button loading={reindex.isPending} onClick={() => reindex.mutate()}>
          <RefreshCw size={14} /> Reindex
        </Button>
        <Button loading={housekeeping.isPending} onClick={() => housekeeping.mutate()}>
          Clean up
        </Button>
      </div>
    </section>
  )
}
