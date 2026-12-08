import { useEffect, useState } from 'react'
import { Command } from 'cmdk'
import {
  Activity,
  Inbox,
  Bell,
  Building2,
  Flame,
  Tag,
  ShoppingCart,
  LineChart,
  Moon,
  Plus,
  Radio,
  Search,
  Settings,
  Sun,
} from 'lucide-react'
import { useRouter } from '@/lib/router'
import { cn } from '@/lib/format'
import { usePageAvailability } from '@/components/StoreKindGate'

export type Theme = 'light' | 'dark' | 'system'

const PAGES = [
  { to: '/', label: 'Search', icon: Search, keywords: 'home find products' },
  { to: '/watches', label: 'Watches', icon: Bell, keywords: 'alerts tracking' },
  {
    to: '/notifications',
    label: 'Alert inbox',
    icon: Inbox,
    keywords: 'notifications failed retry delivery',
  },
  { to: '/property', label: 'Property', icon: Building2, keywords: 'real estate listings map' },
  { to: '/analytics', label: 'Analytics', icon: LineChart, keywords: 'trends charts' },
  {
    to: '/promotions',
    label: 'Promotions',
    icon: Tag,
    keywords: 'brochures offers leaflets supermarkets discounts sales',
  },
  { to: '/lists', label: 'Shopping lists', icon: ShoppingCart, keywords: 'shopping list cart groceries buy' },
  { to: '/deals', label: 'Deals', icon: Flame, keywords: 'best price drops' },
  { to: '/sources', label: 'Sources', icon: Radio, keywords: 'adapters health scrapers' },
  { to: '/settings', label: 'Settings', icon: Settings, keywords: 'telegram llm preferences' },
]

const THEMES = [
  { value: 'light', label: 'Light theme', icon: Sun },
  { value: 'dark', label: 'Dark theme', icon: Moon },
  { value: 'system', label: 'System theme', icon: Activity },
] as const

export const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform)

export function CommandPalette({
  open,
  onOpenChange,
  theme,
  setTheme,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  theme: Theme
  setTheme: (theme: Theme) => void
}) {
  const { navigate } = useRouter()
  const isAvailable = usePageAvailability()
  const [input, setInput] = useState('')

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (
        event.key.toLowerCase() === 'p' &&
        (event.metaKey || event.ctrlKey) &&
        !event.shiftKey &&
        !event.altKey
      ) {
        // Also stops the browser's print dialog, which Ctrl+P opens by default.
        event.preventDefault()
        onOpenChange(!open)
      } else if (event.key === 'Escape' && open) {
        onOpenChange(false)
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onOpenChange])

  useEffect(() => {
    if (!open) return
    setInput('')
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = ''
    }
  }, [open])

  if (!open) return null

  const run = (action: () => void) => {
    onOpenChange(false)
    action()
  }
  const query = input.trim()

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center p-4 pt-[12vh] sm:p-8 sm:pt-[15vh]">
      <div
        className="fixed inset-0 bg-[var(--backdrop)] backdrop-blur-[2px]"
        onClick={() => onOpenChange(false)}
        aria-hidden
      />
      <Command
        label="Command palette"
        className="surface fade-in relative z-10 w-full max-w-lg overflow-hidden shadow-[var(--shadow-pop)]"
      >
        <div className="flex items-center gap-2.5 border-b border-[var(--border)] px-4">
          <Search size={16} className="shrink-0 faint" />
          <Command.Input
            autoFocus
            value={input}
            onValueChange={setInput}
            placeholder="Jump to a page or search products…"
            className="h-12 w-full bg-transparent text-sm outline-none placeholder:text-[var(--text-faint)]"
          />
          <kbd className="hidden rounded border border-[var(--border)] px-1.5 py-0.5 text-[10px] faint sm:block">
            esc
          </kbd>
        </div>
        <Command.List className="max-h-[min(60vh,22rem)] overflow-y-auto p-2 [&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-[11px] [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:text-[var(--text-faint)]">
          <Command.Empty className="px-3 py-8 text-center text-sm muted">Nothing matches.</Command.Empty>

          {query && (
            <Command.Group heading="Search">
              <Item
                icon={Search}
                onSelect={() => run(() => navigate(`/?q=${encodeURIComponent(query)}`))}
                value={`search ${query}`}
                forceMount
              >
                Search for <span className="font-medium">“{query}”</span>
              </Item>
            </Command.Group>
          )}

          <Command.Group heading="Pages">
            {PAGES.filter((page) => isAvailable(page.to)).map((page) => (
              <Item
                key={page.to}
                icon={page.icon}
                value={page.label}
                keywords={page.keywords.split(' ')}
                onSelect={() => run(() => navigate(page.to))}
              >
                {page.label}
              </Item>
            ))}
          </Command.Group>

          <Command.Group heading="Actions">
            <Item icon={Plus} value="new watch create" onSelect={() => run(() => navigate('/watches?new=1'))}>
              New watch
            </Item>
          </Command.Group>

          <Command.Group heading="Theme">
            {THEMES.map((option) => (
              <Item
                key={option.value}
                icon={option.icon}
                value={option.label}
                keywords={['theme', 'appearance']}
                onSelect={() => run(() => setTheme(option.value))}
                active={theme === option.value}
              >
                {option.label}
              </Item>
            ))}
          </Command.Group>
        </Command.List>
      </Command>
    </div>
  )
}

function Item({
  icon: Icon,
  children,
  onSelect,
  value,
  keywords,
  active,
  forceMount,
}: {
  icon: typeof Search
  children: React.ReactNode
  onSelect: () => void
  value: string
  keywords?: string[]
  active?: boolean
  forceMount?: boolean
}) {
  return (
    <Command.Item
      value={value}
      keywords={keywords}
      onSelect={onSelect}
      forceMount={forceMount}
      className={cn(
        'flex cursor-default select-none items-center gap-2.5 rounded-[var(--radius-control)] px-3 py-2 text-sm transition-colors',
        'data-[selected=true]:bg-[var(--surface-hover)] data-[selected=true]:text-[var(--text)]',
        active ? 'text-[var(--text)]' : 'muted',
      )}
    >
      <Icon size={15} className={active ? 'text-[var(--accent)]' : ''} />
      <span className="flex-1">{children}</span>
      {active && <span className="text-[11px] faint">current</span>}
    </Command.Item>
  )
}
