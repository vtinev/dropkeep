import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, ErrorNote, Input, Select, useToast } from './ui'
import { packsApi } from '@/lib/packs'
import { setRegionalFormat } from '@/lib/format'
import { browserLocale, browserTimezone, currencyLabel, timezones } from '@/lib/regionDefaults'

export type RegionalValues = { locale: string; timezone: string; currency: string }

/** Throws when the browser cannot format with this locale and currency. */
export function checkRegional({ locale, currency }: RegionalValues) {
  new Intl.NumberFormat(locale, { style: 'currency', currency }).format(1)
}

/** Language, timezone and currency inputs, shared by Settings and the setup wizard. */
export function RegionalFields({
  value,
  onChange,
  currencies,
}: {
  value: RegionalValues
  onChange: (value: RegionalValues) => void
  currencies: string[]
}) {
  const zones = timezones()
  // A saved value the browser does not list must stay selectable.
  const zoneOptions = zones.includes(value.timezone) ? zones : [value.timezone, ...zones]
  const currencyOptions = currencies.includes(value.currency) ? currencies : [value.currency, ...currencies]
  return (
    <div className="grid gap-3 sm:grid-cols-3">
      <label className="space-y-1.5 text-xs muted">
        <span>Language and number format</span>
        <Input
          value={value.locale}
          onChange={(event) => onChange({ ...value, locale: event.target.value })}
          placeholder={browserLocale()}
        />
      </label>
      <label className="space-y-1.5 text-xs muted">
        <span>Timezone for alerts</span>
        {zones.length ? (
          <Select
            value={value.timezone}
            onChange={(event) => onChange({ ...value, timezone: event.target.value })}
          >
            {zoneOptions.map((zone) => (
              <option key={zone} value={zone}>
                {zone}
              </option>
            ))}
          </Select>
        ) : (
          <Input
            value={value.timezone}
            onChange={(event) => onChange({ ...value, timezone: event.target.value })}
            placeholder={browserTimezone()}
          />
        )}
      </label>
      <label className="space-y-1.5 text-xs muted">
        <span>Currency</span>
        <Select
          value={value.currency}
          onChange={(event) => onChange({ ...value, currency: event.target.value })}
        >
          {currencyOptions.map((code) => (
            <option key={code} value={code}>
              {currencyLabel(code, value.locale)}
            </option>
          ))}
        </Select>
      </label>
    </div>
  )
}

export function RegionalSettings() {
  const client = useQueryClient()
  const toast = useToast()
  const preferences = useQuery({
    queryKey: ['regional'],
    queryFn: packsApi.regional,
  })
  const [values, setValues] = useState<RegionalValues>({
    locale: browserLocale(),
    timezone: browserTimezone(),
    currency: '',
  })
  useEffect(() => {
    if (preferences.data) {
      setValues({
        locale: preferences.data.locale,
        timezone: preferences.data.timezone,
        currency: preferences.data.currency,
      })
    }
  }, [preferences.data])
  const save = useMutation({
    mutationFn: async () => {
      // Intl validates the locale before it becomes a persisted display preference.
      checkRegional(values)
      return packsApi.saveRegional(values)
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
        Choose any combination of countries below. Each store keeps its own currency and timezone; prices,
        filters and alert targets are shown and entered in the currency you choose here.
      </p>
      {preferences.data && (
        <RegionalFields value={values} onChange={setValues} currencies={preferences.data.currencies} />
      )}
      {(save.error || preferences.error) && <ErrorNote error={save.error || preferences.error} />}
      <Button size="sm" loading={save.isPending} disabled={!preferences.data} onClick={() => save.mutate()}>
        Save preferences
      </Button>
      {preferences.data && <p className="text-xs muted">{preferences.data.rate_note}</p>}
    </section>
  )
}
