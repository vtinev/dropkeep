import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Button, useToast } from '@/components/ui'
import { api } from '@/lib/api'
import { downloadFile } from '@/lib/download'

/** Export and import watches and preferences as a JSON file. */
export function TransferSettings() {
  const client = useQueryClient()
  const toast = useToast()
  const [transferBusy, setTransferBusy] = useState(false)
  const [transferError, setTransferError] = useState('')
  return (
    <section className="surface p-5 xl:col-span-2">
      <h2 className="font-semibold">Move watches & preferences</h2>
      <p className="mt-1 text-sm muted">
        Export a JSON configuration or add watches from another installation. Credentials and price history
        stay out of the export. Product links refresh on their next scheduled check.
      </p>
      {transferError && (
        <p role="alert" className="mt-3 text-sm text-[var(--color-up)]">
          {transferError}
        </p>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Button
          loading={transferBusy}
          onClick={async () => {
            setTransferBusy(true)
            setTransferError('')
            try {
              const config = await api.exportConfiguration()
              downloadFile(
                JSON.stringify(
                  { ...config, browser: { theme: localStorage.getItem('pricewatch.theme') || 'system' } },
                  null,
                  2,
                ),
                'pricewatch-config.json',
              )
            } catch (error) {
              setTransferError(error instanceof Error ? error.message : 'Export failed')
            } finally {
              setTransferBusy(false)
            }
          }}
        >
          Export configuration
        </Button>
        <label className="text-sm">
          Import configuration
          <input
            aria-label="Import configuration"
            className="ml-3 max-w-full text-xs"
            type="file"
            accept="application/json,.json"
            disabled={transferBusy}
            onChange={async (event) => {
              const file = event.target.files?.[0]
              event.target.value = ''
              if (!file) return
              setTransferBusy(true)
              setTransferError('')
              try {
                if (file.size > 2_000_000) throw new Error('Choose a configuration smaller than 2 MB.')
                const config = JSON.parse(await file.text())
                const result = await api.importConfiguration(config)
                if (['light', 'dark', 'system'].includes(config.browser?.theme)) {
                  localStorage.setItem('pricewatch.theme', config.browser.theme)
                  window.dispatchEvent(new Event('pricewatch:theme'))
                }
                await client.invalidateQueries()
                toast(`Imported ${result.created} watches; ${result.skipped} already present`)
              } catch (error) {
                setTransferError(error instanceof Error ? error.message : 'Import failed')
              } finally {
                setTransferBusy(false)
              }
            }}
          />
        </label>
      </div>
    </section>
  )
}
