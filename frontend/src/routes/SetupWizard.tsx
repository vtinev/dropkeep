import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check } from 'lucide-react'
import { Badge, Button, Checkbox, ErrorNote, Skeleton, useToast } from '@/components/ui'
import { checkRegional, RegionalFields } from '@/components/RegionalSettings'
import type { RegionalValues } from '@/components/RegionalSettings'
import { TelegramSettings } from '@/components/settings/TelegramSettings'
import { cn, setRegionalFormat } from '@/lib/format'
import { packsApi } from '@/lib/packs'
import type { SourcePack } from '@/lib/packs'
import { browserLocale, browserTimezone, guessCurrency } from '@/lib/regionDefaults'
import { useRouter } from '@/lib/router'
import { LOGO_URL } from '@/lib/paths'

const STEPS = ['Region', 'Stores', 'Alerts'] as const

const packCountries = (pack: SourcePack) =>
  [...new Set(pack.sources.map((source) => source.country).filter(Boolean))].sort().join(', ')

function sample(values: RegionalValues): string {
  try {
    return new Intl.NumberFormat(values.locale, { style: 'currency', currency: values.currency }).format(
      1234.5,
    )
  } catch {
    return ''
  }
}

/** First-run setup: region and currency, a first set of stores, then alerts. */
export function SetupWizard() {
  const client = useQueryClient()
  const toast = useToast()
  const { navigate } = useRouter()
  const [step, setStep] = useState(0)

  const regional = useQuery({ queryKey: ['regional'], queryFn: packsApi.regional })
  const bundled = useQuery({ queryKey: ['bundled-packs'], queryFn: packsApi.bundled })
  const installed = useQuery({ queryKey: ['source-packs'], queryFn: packsApi.installed })

  const [values, setValues] = useState<RegionalValues | null>(null)
  useEffect(() => {
    if (!regional.data || values) return
    const saved = regional.data
    // Saved preferences win; a new installation starts from what the browser reports.
    setValues(
      saved.configured
        ? { locale: saved.locale, timezone: saved.timezone, currency: saved.currency }
        : {
            locale: browserLocale(),
            timezone: browserTimezone(),
            currency: guessCurrency(browserLocale(), saved.currencies, saved.currency),
          },
    )
  }, [regional.data, values])

  const saveRegion = useMutation({
    mutationFn: async () => {
      if (!values) throw new Error('Preferences are still loading')
      checkRegional(values)
      return packsApi.saveRegional(values)
    },
    onSuccess: (data) => {
      setRegionalFormat(data)
      client.setQueryData(['regional'], data)
      setStep(1)
    },
  })

  const [chosen, setChosen] = useState<string[]>([])
  const isInstalled = (pack: SourcePack) =>
    Boolean(installed.data?.some(({ document }) => document.id === pack.id))
  const installPacks = useMutation({
    mutationFn: async () => {
      for (const pack of bundled.data ?? []) {
        if (chosen.includes(pack.id) && !isInstalled(pack)) await packsApi.install(pack, 'keep', true)
      }
    },
    onSettled: () => {
      client.invalidateQueries({ queryKey: ['source-packs'] })
      client.invalidateQueries({ queryKey: ['sources-health'] })
      client.invalidateQueries({ queryKey: ['sources'] })
    },
    onSuccess: () => {
      setChosen([])
      setStep(2)
    },
  })

  const finish = useMutation({
    mutationFn: (_skipped: boolean) => packsApi.finishSetup(),
    onSuccess: (data, skipped) => {
      client.setQueryData(['regional'], data)
      if (!skipped) toast('Dropkeep is ready')
      navigate('/', { replace: true })
    },
  })

  return (
    <main className="grid min-h-dvh place-items-center px-4 py-8">
      <section className="surface w-full max-w-2xl p-4 sm:p-6" aria-labelledby="setup-title">
        <div className="flex items-start justify-between gap-3">
          <div>
            <img src={LOGO_URL} alt="" className="mb-4 h-10 w-10" />
            <h1 id="setup-title" className="text-2xl font-semibold tracking-tight">
              Set up Dropkeep
            </h1>
          </div>
          <Button size="sm" variant="ghost" loading={finish.isPending} onClick={() => finish.mutate(true)}>
            Skip setup
          </Button>
        </div>

        <ol className="my-6 flex gap-2" aria-label="Setup steps">
          {STEPS.map((title, index) => (
            <li
              key={title}
              aria-current={index === step ? 'step' : undefined}
              className={cn(
                'flex flex-1 items-center gap-2 border-t-2 pt-2 text-sm',
                index <= step ? 'border-[var(--accent)]' : 'border-[var(--border)] muted',
                index === step && 'font-medium',
              )}
            >
              {index < step ? <Check size={14} aria-hidden /> : <span className="tnum">{index + 1}.</span>}
              {title}
              <span className="sr-only">{index < step ? ' (done)' : ''}</span>
            </li>
          ))}
        </ol>

        {step === 0 && (
          <div className="space-y-4">
            <div>
              <h2 className="font-semibold">Where are you?</h2>
              <p className="text-sm muted">
                These decide how dates and prices look and when alerts may arrive. Prices from stores that
                charge in another currency are converted to yours.
              </p>
            </div>
            {values && regional.data ? (
              <>
                <RegionalFields value={values} onChange={setValues} currencies={regional.data.currencies} />
                {sample(values) && (
                  <p className="text-sm muted">
                    Prices will look like <strong className="tnum">{sample(values)}</strong>.
                  </p>
                )}
              </>
            ) : (
              !regional.error && <Skeleton className="h-16" />
            )}
            {(regional.error || saveRegion.error) && <ErrorNote error={regional.error || saveRegion.error} />}
            <div className="flex justify-end">
              <Button
                variant="primary"
                disabled={!values}
                loading={saveRegion.isPending}
                onClick={() => saveRegion.mutate()}
              >
                Save and continue
              </Button>
            </div>
          </div>
        )}

        {step === 1 && (
          <div className="space-y-4">
            <div>
              <h2 className="font-semibold">Which stores should it check?</h2>
              <p className="text-sm muted">
                Pick a ready-made set to start with. You can add your own stores or import a pack someone
                shared at any time under Sources.
              </p>
            </div>
            {bundled.isPending && <Skeleton className="h-24" />}
            <div className="grid gap-3 sm:grid-cols-2">
              {bundled.data?.map((pack) => (
                <article
                  key={pack.id}
                  aria-label={pack.name}
                  className="flex flex-col gap-2 rounded-lg border border-[var(--border)] p-3"
                >
                  {isInstalled(pack) ? (
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-medium">{pack.name}</span>
                      <Badge tone="down">installed</Badge>
                    </div>
                  ) : (
                    <Checkbox
                      checked={chosen.includes(pack.id)}
                      onChange={(on) =>
                        setChosen((current) =>
                          on ? [...current, pack.id] : current.filter((id) => id !== pack.id),
                        )
                      }
                      label={pack.name}
                    />
                  )}
                  <p className="text-xs faint">
                    {pack.sources.length} {pack.sources.length === 1 ? 'store' : 'stores'}
                    {packCountries(pack) && ` · ${packCountries(pack)}`}
                  </p>
                  {pack.description && <p className="text-xs muted">{pack.description}</p>}
                </article>
              ))}
            </div>
            {(bundled.error || installPacks.error) && (
              <ErrorNote error={bundled.error || installPacks.error} />
            )}
            <div className="flex justify-between">
              <Button onClick={() => setStep(0)}>Back</Button>
              <Button
                variant="primary"
                loading={installPacks.isPending}
                onClick={() => installPacks.mutate()}
              >
                {chosen.length ? 'Install and continue' : 'Continue without stores'}
              </Button>
            </div>
          </div>
        )}

        {step === 2 && (
          <div className="space-y-4">
            <div>
              <h2 className="font-semibold">How should alerts reach you?</h2>
              <p className="text-sm muted">
                Alerts always appear in the inbox here. Telegram is optional, and browser notifications can be
                switched on later in Settings.
              </p>
            </div>
            <TelegramSettings />
            {finish.error && <ErrorNote error={finish.error} />}
            <div className="flex justify-between">
              <Button onClick={() => setStep(1)}>Back</Button>
              <Button variant="primary" loading={finish.isPending} onClick={() => finish.mutate(false)}>
                Finish
              </Button>
            </div>
          </div>
        )}
      </section>
    </main>
  )
}
