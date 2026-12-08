import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, ErrorNote, Input, Select, Skeleton, useToast } from '@/components/ui'
import { SecretField } from '@/components/settings/EnvSettings'
import { api } from '@/lib/api'
import type { SourceSettingState } from '@/lib/api'

/** The keys, cookies and options one source declared it needs, saved with that source. */
export function SourceSettingsPanel({ sourceId, name }: { sourceId: number; name: string }) {
  const client = useQueryClient()
  const toast = useToast()
  const state = useQuery({
    queryKey: ['source-settings', sourceId],
    queryFn: () => api.sourceSettings(sourceId),
  })
  const [draft, setDraft] = useState<Record<string, string>>({})
  const save = useMutation({
    mutationFn: () => api.updateSourceSettings(sourceId, draft),
    onSuccess: (data) => {
      setDraft({})
      client.setQueryData(['source-settings', sourceId], data)
      client.invalidateQueries({ queryKey: ['source-settings'] })
      client.invalidateQueries({ queryKey: ['sources-health'] })
      toast(`${name} settings saved`)
    },
  })
  if (state.isPending) return <Skeleton className="h-24" />
  if (state.error) return <ErrorNote error={state.error} />
  const { fields, shared_with: sharedWith } = state.data
  const dirty = Object.keys(draft).length > 0
  const set = (id: string, value: string | undefined) =>
    setDraft((current) => {
      const next = { ...current }
      if (value === undefined) delete next[id]
      else next[id] = value
      return next
    })
  return (
    <form
      className="mt-3 space-y-4"
      onSubmit={(event) => {
        event.preventDefault()
        save.mutate()
      }}
    >
      {sharedWith.length > 0 && (
        <p className="text-xs muted">Shared with {sharedWith.join(', ')}: saving here sets them for both.</p>
      )}
      <div className="grid gap-4 md:grid-cols-2">
        {fields.map((field) =>
          field.type === 'secret' ? (
            <SecretField
              key={field.id}
              field={{
                label: `${field.label}${field.required ? ' *' : ''}`,
                hint: field.hint,
                placeholder: field.placeholder,
                multiline: /cookie/i.test(field.id + field.label),
              }}
              isSet={field.set}
              pending={draft[field.id]}
              onChange={(value) => set(field.id, value)}
            />
          ) : (
            <PlainField
              key={field.id}
              field={field}
              value={draft[field.id] ?? field.value ?? ''}
              onChange={(value) => set(field.id, value === (field.value ?? '') ? undefined : value)}
            />
          ),
        )}
      </div>
      {save.error && <ErrorNote error={save.error} />}
      <div className="flex justify-end gap-2">
        {dirty && (
          <Button type="button" variant="ghost" onClick={() => setDraft({})}>
            Discard
          </Button>
        )}
        <Button type="submit" variant="primary" size="sm" disabled={!dirty} loading={save.isPending}>
          Save settings
        </Button>
      </div>
    </form>
  )
}

function PlainField({
  field,
  value,
  onChange,
}: {
  field: SourceSettingState
  value: string
  onChange: (value: string) => void
}) {
  const label = `${field.label}${field.required ? ' *' : ''}`
  return (
    <label className="space-y-1.5">
      <span className="text-sm font-medium">{label}</span>
      {field.type === 'choice' ? (
        <Select value={value} onChange={(event) => onChange(event.target.value)}>
          {!field.required && <option value="">Not set</option>}
          {field.options.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </Select>
      ) : (
        <Input
          type={field.type === 'number' ? 'number' : 'text'}
          value={value}
          placeholder={field.placeholder || field.default}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
      {field.hint && <span className="block text-xs faint">{field.hint}</span>}
    </label>
  )
}
