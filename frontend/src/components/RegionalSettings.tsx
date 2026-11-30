import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, ErrorNote, Input, useToast } from './ui'
import { packsApi } from '@/lib/packs'
import { setRegionalFormat } from '@/lib/format'

export function RegionalSettings() {
  const client = useQueryClient()
  const toast = useToast()
  const preferences = useQuery({
    queryKey: ['regional'],
    queryFn: packsApi.regional,
  })
  const [locale, setLocale] = useState(navigator.language || 'en-GB')
  const [timezone, setTimezone] = useState(Intl.DateTimeFormat().resolvedOptions().timeZone)
  const [currency, setCurrency] = useState('EUR')
  useEffect(() => {
    if (preferences.data) {
      setLocale(preferences.data.locale)
      setTimezone(preferences.data.timezone)
      setCurrency(preferences.data.currency)
    }
  }, [preferences.data])
  const save = useMutation({
    mutationFn: async () => {
      // Intl validates the locale before it becomes a persisted display preference.
      new Intl.NumberFormat(locale, { style: 'currency', currency }).format(1)
      return packsApi.saveRegional({ locale, timezone, currency })
    },
    onSuccess: (data) => {
      setRegionalFormat(data)
      client.setQueryData(['regional'], data)
      toast('Regional preferences saved')
    },
  })
  return (
    <section className="surface mb-5 space-y-3 p-4" aria-label="Regional preferences">
      <h2 className="font-semibold">Your region and display preferences</h2>
      <p className="text-sm muted">
        Choose any combination of countries below. Merchant currencies and timezones stay separate from these
        preferences. Watch targets and comparison filters use EUR.
      </p>
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="text-xs muted">
          Display locale
          <Input value={locale} onChange={(e) => setLocale(e.target.value)} placeholder="en-GB" />
        </label>
        <label className="text-xs muted">
          Notification timezone
          <Input value={timezone} onChange={(e) => setTimezone(e.target.value)} placeholder="Europe/Berlin" />
        </label>
        <label className="text-xs muted">
          Display currency
          <Input value={currency} onChange={(e) => setCurrency(e.target.value.toUpperCase())} maxLength={3} />
        </label>
      </div>
      {(save.error || preferences.error) && <ErrorNote error={save.error || preferences.error} />}
      <Button size="sm" loading={save.isPending} onClick={() => save.mutate()}>
        Save preferences
      </Button>
      {preferences.data?.currency !== 'EUR' && preferences.data && (
        <p className="text-xs muted">{preferences.data.rate_note}</p>
      )}
    </section>
  )
}
