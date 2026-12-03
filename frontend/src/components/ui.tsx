/**
 * Small, hand-rolled primitives.
 *
 * Deliberately not a component library: the whole UI needs maybe eight
 * primitives, and owning them keeps the visual language consistent and the
 * bundle small.
 */
import { createContext, useContext, useEffect, useRef, useState } from 'react'
import type { ComponentPropsWithRef, ReactNode, SelectHTMLAttributes } from 'react'
import { AlertTriangle, Check, ChevronDown, Circle, Loader2, X } from 'lucide-react'
import { cn } from '@/lib/format'

// ------------------------------------------------------------------ Button
type ButtonProps = ComponentPropsWithRef<'button'> & {
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger'
  size?: 'sm' | 'md' | 'icon'
  loading?: boolean
}

export function Button({
  variant = 'secondary',
  size = 'md',
  loading,
  className,
  children,
  disabled,
  ...props
}: ButtonProps) {
  return (
    <button
      {...props}
      disabled={disabled || loading}
      className={cn(
        'inline-flex items-center justify-center gap-2 font-medium transition-[background-color,border-color,color,scale,filter] duration-150 motion-reduce:transition-none',
        'rounded-[var(--radius-control)] disabled:opacity-45 disabled:pointer-events-none',
        'active:scale-[0.98] whitespace-nowrap',
        size === 'sm' && 'h-8 px-3 text-[13px]',
        size === 'md' && 'h-9.5 px-4 text-sm',
        size === 'icon' && 'h-11 w-11 sm:h-9 sm:w-9',
        variant === 'primary' &&
          'bg-[var(--color-accent-700)] text-white hover:brightness-110 shadow-[var(--shadow-card)]',
        variant === 'secondary' &&
          'bg-[var(--surface)] border border-[var(--border)] hover:bg-[var(--surface-hover)] hover:border-[var(--border-strong)]',
        variant === 'ghost' && 'hover:bg-[var(--surface-hover)]',
        variant === 'danger' &&
          'bg-transparent border border-[var(--border)] text-[var(--color-up)] hover:bg-[var(--color-up)]/8 hover:border-[var(--color-up)]/40',
        className,
      )}
    >
      {loading && <Loader2 size={15} className="animate-spin" />}
      {children}
    </button>
  )
}

// ------------------------------------------------------------------ Input
export function Input({ className, ...props }: ComponentPropsWithRef<'input'>) {
  return (
    <input
      {...props}
      className={cn(
        'h-9.5 w-full min-w-0 rounded-[var(--radius-control)] bg-[var(--surface)] px-3 text-sm',
        'border border-[var(--border)] transition-colors',
        'placeholder:text-[var(--text-faint)]',
        'hover:border-[var(--border-strong)] focus:border-[var(--accent)]',
        'focus:ring-2 focus:ring-[var(--accent)]/15',
        className,
      )}
    />
  )
}

export function Select({ className, children, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <div className="relative">
      <select
        {...props}
        className={cn(
          'h-9.5 w-full appearance-none rounded-[var(--radius-control)] bg-[var(--surface)]',
          'border border-[var(--border)] pl-3 pr-9 text-sm transition-colors',
          'hover:border-[var(--border-strong)] focus:border-[var(--accent)]',
          'focus:ring-2 focus:ring-[var(--accent)]/15',
          className,
        )}
      >
        {children}
      </select>
      <ChevronDown
        size={15}
        className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 faint"
      />
    </div>
  )
}

// ------------------------------------------------------------------ Badge
export function Badge({
  children,
  tone = 'neutral',
  className,
}: {
  children: ReactNode
  tone?: 'neutral' | 'accent' | 'up' | 'down' | 'warn'
  className?: string
}) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium leading-5',
        tone === 'neutral' && 'bg-[var(--bg-subtle)] muted border border-[var(--border)]',
        tone === 'accent' && 'bg-[var(--accent-soft)] text-[var(--accent)]',
        tone === 'up' && 'bg-[var(--color-up)]/12 text-[var(--color-up)]',
        tone === 'down' && 'bg-[var(--color-down)]/12 text-[var(--color-down)]',
        tone === 'warn' && 'bg-amber-500/12 text-amber-600 dark:text-amber-400',
        className,
      )}
    >
      {children}
    </span>
  )
}

// ------------------------------------------------------------------ Toggle
export function Toggle({
  checked,
  onChange,
  label,
}: {
  checked: boolean
  onChange: (value: boolean) => void
  label?: string
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={cn(
        'relative h-6 w-11 shrink-0 rounded-full p-0.5 transition-colors',
        checked ? 'bg-[var(--accent)]' : 'bg-[var(--border-strong)]',
      )}
    >
      <span
        className={cn(
          'block h-5 w-5 rounded-full bg-white shadow-sm transition-transform',
          checked ? 'translate-x-5' : 'translate-x-0',
        )}
      />
    </button>
  )
}

export function Checkbox({
  checked,
  onChange,
  label,
  title,
}: {
  checked: boolean
  onChange: (v: boolean) => void
  label: string
  title?: string
}) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={checked}
      title={title}
      onClick={() => onChange(!checked)}
      className="flex items-center gap-2 text-sm"
    >
      <span
        className={cn(
          'grid h-4.5 w-4.5 place-items-center rounded border transition-colors',
          checked
            ? 'border-[var(--accent)] bg-[var(--color-accent-700)] text-white'
            : 'border-[var(--border-strong)]',
        )}
      >
        {checked && <Check size={12} strokeWidth={3} />}
      </span>
      {label}
    </button>
  )
}

// ------------------------------------------------------------------ Feedback
export function Skeleton({ className }: { className?: string }) {
  return <div className={cn('skeleton', className)} />
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: ReactNode
  title: string
  description?: string
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
      {icon && <div className="mb-3 faint">{icon}</div>}
      <p className="font-medium">{title}</p>
      {description && <p className="mt-1 max-w-sm text-sm muted">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

export function ErrorNote({ error }: { error: unknown }) {
  const message = error instanceof Error ? error.message : String(error)
  return (
    <div className="surface border-[var(--color-up)]/30 bg-[var(--color-up)]/5 p-4 text-sm">
      <p className="font-medium text-[var(--color-up)]">Something went wrong</p>
      <p className="mt-1 muted">{message}</p>
    </div>
  )
}

// ------------------------------------------------------------------ Modal
export function Modal({
  open,
  onClose,
  title,
  children,
  wide,
}: {
  open: boolean
  onClose: () => void
  title: string
  children: ReactNode
  wide?: boolean
}) {
  const dialogRef = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const dialog = dialogRef.current
    if (!open || !dialog) return
    const focused = document.activeElement
    const previousOverflow = document.body.style.overflow
    dialog.showModal()
    document.body.style.overflow = 'hidden'
    return () => {
      dialog.close()
      document.body.style.overflow = previousOverflow
      if (focused instanceof HTMLElement && focused.isConnected) focused.focus({ preventScroll: true })
    }
  }, [open])

  if (!open) return null
  return (
    <dialog
      ref={dialogRef}
      aria-label={title}
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
      className={cn(
        'surface fixed inset-0 m-auto max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] overflow-auto text-[var(--text)] shadow-[var(--shadow-pop)] backdrop:bg-black/40',
        wide ? 'max-w-3xl' : 'max-w-lg',
      )}
    >
      <div>
        <header className="flex items-center justify-between border-b border-[var(--border)] px-5 py-3.5">
          <h2 className="font-semibold">{title}</h2>
          <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close">
            <X size={16} />
          </Button>
        </header>
        <div className="p-5">{children}</div>
      </div>
    </dialog>
  )
}

// ------------------------------------------------------------------ Toast
type Toast = { id: number; message: string; tone: 'ok' | 'error' }
const ToastContext = createContext<(message: string, tone?: 'ok' | 'error') => void>(() => {})
export const useToast = () => useContext(ToastContext)

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([])
  const counter = useRef(0)

  const push = (message: string, tone: 'ok' | 'error' = 'ok') => {
    const id = ++counter.current
    setToasts((prev) => [...prev, { id, message, tone }])
    setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), 4000)
  }

  return (
    <ToastContext.Provider value={push}>
      {children}
      <div className="pointer-events-none fixed bottom-4 right-4 z-[60] flex flex-col gap-2">
        {toasts.map((toast) => (
          <div
            key={toast.id}
            className={cn(
              'surface fade-in pointer-events-auto px-4 py-2.5 text-sm shadow-[var(--shadow-pop)]',
              toast.tone === 'error' && 'border-[var(--color-up)]/40',
            )}
          >
            {toast.message}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}

// ------------------------------------------------------------------ Misc
export function Stat({ label, value, sub }: { label: string; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className="surface px-4 py-3">
      <p className="text-xs uppercase tracking-wide faint">{label}</p>
      <p className="mt-1 text-2xl font-semibold tnum">{value}</p>
      {sub && <p className="mt-0.5 text-xs muted">{sub}</p>}
    </div>
  )
}

export function SegmentedControl<T extends string>({
  value,
  onChange,
  options,
}: {
  value: T
  onChange: (value: T) => void
  options: { value: T; label: string }[]
}) {
  return (
    <div className="inline-flex rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--bg-subtle)] p-0.5">
      {options.map((option) => (
        <button
          key={option.value}
          onClick={() => onChange(option.value)}
          className={cn(
            'rounded-[6px] px-3 py-1 text-[13px] font-medium transition-colors',
            value === option.value
              ? 'bg-[var(--surface)] shadow-[var(--shadow-card)]'
              : 'muted hover:text-[var(--text)]',
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}

/** One source's progress during a live search: pulsing while it runs, then a
 * tick or a warning with `detail` next to its name. */
export function SourceChip({
  label,
  status,
  detail,
  error,
}: {
  label: string
  status: string
  detail: ReactNode
  error?: string
}) {
  const failed = status === 'error' || status === 'degraded'
  return (
    <span
      title={error}
      className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-subtle)] px-2.5 py-1 text-xs"
    >
      {status === 'done' ? (
        <Check size={12} className="text-[var(--color-down)]" />
      ) : failed ? (
        <AlertTriangle size={12} className="text-[var(--color-up)]" />
      ) : (
        <Circle size={10} className="animate-pulse text-[var(--accent)]" fill="currentColor" />
      )}
      <span>{label}</span>
      {detail != null && <span className="faint tnum">{detail}</span>}
    </span>
  )
}

export function Spinner({ className }: { className?: string }) {
  return <Loader2 size={16} className={cn('animate-spin', className)} />
}
