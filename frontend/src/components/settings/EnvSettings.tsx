import { useState, type ReactNode } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, ErrorNote, Input, Toggle, useToast } from '@/components/ui'
import { api } from '@/lib/api'

export type EnvField = {
  key: string
  label: string
  hint?: ReactNode
  type: 'text' | 'url' | 'number' | 'secret' | 'toggle'
  /** Secrets that hold long values (cookies) get a text area. */
  multiline?: boolean
  placeholder?: string
  min?: number
  max?: number
  step?: number
}

type Values = Record<string, unknown>

/**
 * Settings that used to live only in `.env`. Saved in Dropkeep's database, they apply at once and
 * override the file. Secrets are write-only: the server reports only whether one is set.
 */
export function EnvSettings({
  title,
  icon,
  description,
  fields,
  values,
}: {
  title: string
  icon: ReactNode
  description: ReactNode
  fields: EnvField[]
  values: Values
}) {
  const client = useQueryClient()
  const toast = useToast()
  const [draft, setDraft] = useState<Values>({})
  const dirty = Object.keys(draft).length > 0
  const save = useMutation({
    mutationFn: () =>
      api.updateSettings(
        Object.fromEntries(
          Object.entries(draft).map(([key, value]) => {
            const field = fields.find((item) => item.key === key)
            return [key, field?.type === 'number' ? Number(value) : value]
          }),
        ),
      ),
    onSuccess: () => {
      setDraft({})
      client.invalidateQueries({ queryKey: ['settings'] })
      client.invalidateQueries({ queryKey: ['llm'] })
      toast(`${title} saved`)
    },
  })
  const change = (key: string, value: unknown) => setDraft((current) => ({ ...current, [key]: value }))
  const forget = (key: string) =>
    setDraft((current) => Object.fromEntries(Object.entries(current).filter(([name]) => name !== key)))
  const current = (key: string) => (key in draft ? draft[key] : values[key])

  return (
    <section className="p-5">
      <h3 className="flex items-center gap-2 text-base font-medium">
        {icon} {title}
      </h3>
      <p className="mt-1 mb-4 text-sm muted">{description}</p>
      <div className="grid gap-4 md:grid-cols-2">
        {fields.map((field) =>
          field.type === 'secret' ? (
            <SecretField
              key={field.key}
              field={field}
              isSet={values[field.key] === true}
              pending={draft[field.key] as string | undefined}
              onChange={(value) => (value === undefined ? forget(field.key) : change(field.key, value))}
            />
          ) : field.type === 'toggle' ? (
            <div
              key={field.key}
              className="flex items-center justify-between gap-3 rounded-lg border border-[var(--border)] px-3 py-2"
            >
              <div>
                <p className="text-sm font-medium">{field.label}</p>
                {field.hint && <p className="text-xs faint">{field.hint}</p>}
              </div>
              <Toggle
                checked={Boolean(current(field.key))}
                onChange={(value) => change(field.key, value)}
                label={field.label}
              />
            </div>
          ) : (
            <label key={field.key} className="space-y-1.5">
              <span className="text-sm font-medium">{field.label}</span>
              <Input
                type={field.type === 'number' ? 'number' : field.type === 'url' ? 'url' : 'text'}
                value={String(current(field.key) ?? '')}
                min={field.min}
                max={field.max}
                step={field.step}
                placeholder={field.placeholder}
                onChange={(event) => change(field.key, event.target.value)}
              />
              {field.hint && <span className="block text-xs faint">{field.hint}</span>}
            </label>
          ),
        )}
      </div>
      {save.error && (
        <div className="mt-4">
          <ErrorNote error={save.error} />
        </div>
      )}
      <div className="mt-4 flex justify-end gap-2">
        {dirty && (
          <Button variant="ghost" onClick={() => setDraft({})}>
            Discard
          </Button>
        )}
        <Button variant="primary" disabled={!dirty} loading={save.isPending} onClick={() => save.mutate()}>
          Save {title.toLowerCase()}
        </Button>
      </div>
    </section>
  )
}

/** A write-only value: shows whether it is set, and offers Replace and Clear, never the value. */
export function SecretField({
  field,
  isSet,
  pending,
  onChange,
}: {
  field: { label: string; hint?: ReactNode; placeholder?: string; multiline?: boolean }
  isSet: boolean
  pending: string | undefined
  /** A new value, '' to clear, or undefined to leave it as it is. */
  onChange: (value: string | undefined) => void
}) {
  const [open, setOpen] = useState(false)
  const clearing = pending === ''
  const replacing = !!pending
  const state = clearing ? 'Will be cleared' : replacing ? 'Will be saved' : isSet ? 'Set' : 'Not set'
  const inputProps = {
    'aria-label': field.label,
    value: pending ?? '',
    placeholder: field.placeholder || (isSet ? 'Enter a new value' : 'Paste the value'),
    autoComplete: 'off',
    spellCheck: false,
  }
  return (
    <div className={field.multiline ? 'space-y-1.5 md:col-span-2' : 'space-y-1.5'}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium">{field.label}</span>
        <Badge tone={clearing ? 'warn' : isSet || replacing ? 'down' : 'neutral'}>{state}</Badge>
      </div>
      {open || !isSet ? (
        field.multiline ? (
          <textarea
            {...inputProps}
            rows={3}
            className="w-full rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2 font-mono text-xs focus:border-[var(--accent)] focus:outline-none"
            onChange={(event) => onChange(event.target.value || undefined)}
          />
        ) : (
          <Input
            {...inputProps}
            type="password"
            onChange={(event) => onChange(event.target.value || undefined)}
          />
        )
      ) : (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" onClick={() => setOpen(true)}>
            Replace
          </Button>
          {clearing ? (
            <Button size="sm" variant="ghost" onClick={() => onChange(undefined)}>
              Keep it
            </Button>
          ) : (
            <Button size="sm" variant="ghost" onClick={() => onChange('')}>
              Clear
            </Button>
          )}
        </div>
      )}
      {field.hint && <p className="text-xs faint">{field.hint}</p>}
    </div>
  )
}
