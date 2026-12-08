import type { ReactNode } from 'react'
import { Chip } from '@/components/watchParts'
import { Skeleton } from '@/components/ui'
import { cn } from '@/lib/format'

export type PickerSource = {
  key: string
  name: string
  /** Group heading shown before the first source of each group. */
  group?: string
  /** Small trailing figure, such as a result count. */
  count?: number | null
  /** Marks a source that failed or needs attention. */
  warn?: string
  title?: string
}

const chip = 'h-8 shrink-0 px-3 text-[13px]'

/** Toggle chips for choosing stores, the way Promotions does: none selected means all. */
export function SourcePicker({
  label = 'Stores',
  sources,
  selected,
  onToggle,
  onClear,
  allLabel = 'All stores',
  loading,
  extra,
}: {
  label?: string
  sources: PickerSource[]
  selected: string[]
  onToggle: (key: string) => void
  onClear: () => void
  allLabel?: string
  loading?: boolean
  extra?: ReactNode
}) {
  if (loading) return <Skeleton className="h-8 w-full max-w-xl" />
  if (!sources.length) return null
  return (
    <div
      role="group"
      aria-label={label}
      className="-mx-3 flex gap-2 overflow-x-auto px-3 pb-1 sm:mx-0 sm:flex-wrap sm:overflow-visible sm:px-0 sm:pb-0"
    >
      <Chip className={chip} active={!selected.length} onClick={onClear}>
        {allLabel}
        <span className="tnum opacity-70">{sources.length}</span>
      </Chip>
      {sources.map((source, index) => {
        const divider = source.group && source.group !== sources[index - 1]?.group
        return (
          <span key={source.key} className="contents">
            {divider && (
              <span className="hidden shrink-0 items-center pl-2 text-xs faint sm:inline-flex">
                {source.group}
              </span>
            )}
            <Chip
              className={chip}
              active={selected.includes(source.key)}
              onClick={() => onToggle(source.key)}
              title={source.warn ?? source.title}
            >
              {source.warn && <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-[var(--warn)]" />}
              {source.name}
              {source.count != null && (
                <span className={cn('tnum', source.count ? 'opacity-70' : 'opacity-40')}>{source.count}</span>
              )}
            </Chip>
          </span>
        )
      })}
      {extra}
    </div>
  )
}

/** Toggle a key in a selection list. */
export const toggled = (list: string[], key: string) =>
  list.includes(key) ? list.filter((item) => item !== key) : [...list, key]

/** One-choice chip row, for small sets like sort order or condition. */
export function ChoiceChips<T extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string
  options: { value: T; label: string }[]
  value: T
  onChange: (value: T) => void
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-1.5">
      <span className="mr-1 text-xs faint">{label}</span>
      {options.map((option) => (
        <Chip
          key={option.value}
          className="h-7 px-2.5"
          active={value === option.value}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </Chip>
      ))}
    </div>
  )
}
