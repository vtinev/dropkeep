import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { AlertTriangle } from 'lucide-react'
import { api } from '@/lib/api'
import { cn } from '@/lib/format'

/** Building blocks shared by every watch/alert modal so they look and read alike. */

export const Section = ({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) => (
  <section className="space-y-2">
    <div>
      <h3 className="text-sm font-medium">{title}</h3>
      {hint && <p className="text-xs faint">{hint}</p>}
    </div>
    {children}
  </section>
)

export function Chip({
  active,
  onClick,
  children,
  title,
  className,
}: {
  active: boolean
  onClick: () => void
  children: ReactNode
  title?: string
  className?: string
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      title={title}
      className={cn(
        'inline-flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-xs transition-colors',
        active
          ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-medium text-[var(--accent)]'
          : 'border-[var(--border)] bg-[var(--surface)] muted hover:border-[var(--border-strong)] hover:text-[var(--text)]',
        className,
      )}
    >
      {children}
    </button>
  )
}

export function TelegramWarning() {
  const telegram = useQuery({ queryKey: ['telegram-status'], queryFn: api.telegramStatus, staleTime: 60_000 })
  if (!telegram.data || telegram.data.paired) return null
  return (
    <p className="flex items-start gap-2 rounded-[var(--radius-control)] border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-700 dark:text-amber-300">
      <AlertTriangle size={16} className="mt-0.5 shrink-0" />
      Telegram isn't paired yet, so messages can't be delivered. Pair it under Settings → Telegram; alerts
      start sending once it is.
    </p>
  )
}

/** A message plus the individual problems the server listed, if any. */
export function readableProblems(message: string): { message: string; problems: string[] } {
  try {
    const detail = JSON.parse(message) as unknown
    if (detail && typeof detail === 'object' && !Array.isArray(detail) && 'problems' in detail) {
      const { message: summary, problems } = detail as { message?: string; problems?: unknown }
      return {
        message: summary ?? 'Something is wrong with this request.',
        problems: Array.isArray(problems) ? problems.map(String) : [],
      }
    }
  } catch {
    /* Not structured; fall through to the plain message. */
  }
  return { message: readableError(message), problems: [] }
}

/** FastAPI 422 details arrive as JSON; show the first message in plain words. */
export function readableError(message: string): string {
  try {
    const parsed = JSON.parse(message) as { msg?: string }[] | { message?: string }
    if (!Array.isArray(parsed)) return parsed.message ?? message
    const detail = parsed
    const first = detail[0]?.msg ?? message
    return first.replace(/^Value error, /, '').replace(/^./, (c) => c.toUpperCase())
  } catch {
    return message
  }
}
