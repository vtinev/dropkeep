import { KeyRound } from 'lucide-react'
import { Button, Input } from '@/components/ui'
import { setToken } from '@/lib/api'

/** The bearer token stored in this browser. */
export function ApiAccessSettings({
  apiToken,
  setApiToken: changeToken,
}: {
  apiToken: string
  setApiToken: (value: string) => void
}) {
  return (
    <section className="p-5">
      <h3 className="mb-1 flex items-center gap-2 text-base font-medium">
        <KeyRound size={17} /> API access
      </h3>
      <p className="mb-4 text-sm muted">Stored only in this browser and sent as a bearer token.</p>
      <div className="flex gap-2">
        <Input
          type="password"
          value={apiToken}
          onChange={(event) => changeToken(event.target.value)}
          placeholder="Shared API token"
        />
        <Button
          onClick={() => {
            setToken(apiToken)
            location.reload()
          }}
          disabled={!apiToken.trim()}
        >
          Save
        </Button>
      </div>
    </section>
  )
}
