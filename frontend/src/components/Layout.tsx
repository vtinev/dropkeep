import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import {
  Activity,
  Inbox,
  Bell,
  Flame,
  Building2,
  LineChart,
  Menu,
  Moon,
  Radio,
  Search,
  Settings,
  ShoppingCart,
  Sun,
  Tag,
  X,
} from 'lucide-react'
import { Link, useRouter } from '@/lib/router'
import { cn } from '@/lib/format'
import { Badge, Button } from '@/components/ui'
import { CommandPalette, isMac } from '@/components/CommandPalette'
import type { Theme } from '@/components/CommandPalette'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { usePageAvailability } from '@/components/StoreKindGate'

// Grouped by what you are doing: finding prices, following them, or setting up.
const NAV_GROUPS = [
  {
    label: 'Find',
    items: [
      { to: '/', label: 'Search', icon: Search },
      { to: '/deals', label: 'Deals', icon: Flame },
      { to: '/promotions', label: 'Promotions', icon: Tag },
      { to: '/property', label: 'Property', icon: Building2 },
    ],
  },
  {
    label: 'Track',
    items: [
      { to: '/watches', label: 'Watches', icon: Bell },
      { to: '/notifications', label: 'Alert inbox', icon: Inbox },
      { to: '/lists', label: 'Shopping lists', icon: ShoppingCart },
      { to: '/analytics', label: 'Analytics', icon: LineChart },
    ],
  },
  {
    label: 'Setup',
    items: [
      { to: '/sources', label: 'Sources', icon: Radio },
      { to: '/settings', label: 'Settings', icon: Settings },
    ],
  },
]

function useTheme() {
  const [theme, setTheme] = useState<Theme>(
    () => (localStorage.getItem('dropkeep.theme') as Theme) ?? 'system',
  )
  useEffect(() => {
    const update = () => setTheme((localStorage.getItem('dropkeep.theme') as Theme) || 'system')
    window.addEventListener('dropkeep:theme', update)
    return () => window.removeEventListener('dropkeep:theme', update)
  }, [])
  useEffect(() => {
    const root = document.documentElement
    if (theme === 'system') root.removeAttribute('data-theme')
    else root.setAttribute('data-theme', theme)
    localStorage.setItem('dropkeep.theme', theme)
  }, [theme])
  return { theme, setTheme }
}

export function Layout({ children }: { children: ReactNode }) {
  const { path } = useRouter()
  const { theme, setTheme } = useTheme()
  const [menuOpen, setMenuOpen] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)

  const menuButton = useRef<HTMLButtonElement>(null)
  const closeButton = useRef<HTMLButtonElement>(null)
  const main = useRef<HTMLElement>(null)

  function closeMenu() {
    setMenuOpen(false)
    menuButton.current?.focus()
  }

  useEffect(() => {
    if (menuOpen) closeButton.current?.focus()
  }, [menuOpen])

  const { data: overview } = useQuery({
    queryKey: ['overview'],
    queryFn: api.overview,
    refetchInterval: 60_000,
  })

  const isAvailable = usePageAvailability()
  const isActive = (to: string) => (to === '/' ? path === '/' : path.startsWith(to))

  return (
    <div className="min-h-dvh">
      {/* Sidebar */}
      <aside
        id="primary-navigation"
        onKeyDown={(event) => {
          if (event.key === 'Escape' && menuOpen) closeMenu()
        }}
        className={cn(
          'fixed inset-y-0 left-0 z-40 w-60 border-r border-[var(--border)] bg-[var(--bg-subtle)]',
          'flex flex-col motion-safe:transition-transform lg:visible lg:translate-x-0',
          menuOpen ? 'translate-x-0' : 'invisible -translate-x-full',
        )}
      >
        <div className="flex h-14 items-center gap-2 px-5">
          <img src={`${import.meta.env.BASE_URL}logo.svg`} alt="" className="h-7 w-7" />
          <span className="font-medium tracking-tight">Dropkeep</span>
          <Button
            variant="ghost"
            size="icon"
            className="ml-auto lg:hidden"
            ref={closeButton}
            aria-label="Close navigation"
            onClick={closeMenu}
          >
            <X size={16} />
          </Button>
        </div>

        <div className="px-3 pb-1">
          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            className="flex w-full items-center gap-2 rounded-[var(--radius-control)] border border-[var(--border)] bg-[var(--code)] px-3 py-1.5 text-left text-[13px] muted transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text)]"
          >
            <Search size={14} />
            <span className="flex-1">Jump to…</span>
            <kbd className="rounded border border-[var(--border)] px-1.5 py-0.5 text-[10px] faint">
              {isMac ? '⌘' : 'Ctrl'} K
            </kbd>
          </button>
        </div>

        <nav aria-label="Main navigation" className="min-h-0 flex-1 space-y-4 overflow-y-auto px-3 py-3">
          {NAV_GROUPS.map((group) => {
            const items = group.items.filter((item) => isAvailable(item.to))
            if (!items.length) return null
            return (
              <div key={group.label} role="group" aria-labelledby={`nav-${group.label}`}>
                <p id={`nav-${group.label}`} className="px-3 pb-1 text-xs font-medium faint">
                  {group.label}
                </p>
                <div className="space-y-px">
                  {items.map((item) => {
                    const Icon = item.icon
                    const active = isActive(item.to)
                    return (
                      <Link
                        key={item.to}
                        to={item.to}
                        onClick={() => {
                          if (!menuOpen) return
                          setMenuOpen(false)
                          main.current?.focus()
                        }}
                        aria-current={active ? 'page' : undefined}
                        className={cn(
                          'flex items-center gap-2.5 rounded-[var(--radius-control)] border px-3 py-1.5 text-sm transition-colors',
                          active
                            ? 'border-[var(--border)] bg-[var(--surface)] font-medium text-[var(--text)]'
                            : 'border-transparent muted hover:bg-[var(--surface-hover)] hover:text-[var(--text)]',
                        )}
                      >
                        <Icon size={16} className={active ? 'text-[var(--accent)]' : ''} />
                        {item.label}
                        {item.to === '/sources' && !!overview?.sources_attention && (
                          <Badge tone="warn" className="ml-auto">
                            {overview.sources_attention}
                          </Badge>
                        )}
                      </Link>
                    )
                  })}
                </div>
              </div>
            )
          })}
        </nav>

        <div className="border-t border-[var(--border)] px-3 py-3">
          {overview && (
            <div className="mb-3 space-y-1 px-2 text-xs muted">
              <div className="flex justify-between">
                <span>Tracked</span>
                <span className="tnum">{overview.offers + overview.listings}</span>
              </div>
              <div className="flex justify-between">
                <span>New today</span>
                <span className="tnum">{overview.new_last_24h}</span>
              </div>
            </div>
          )}
          <div className="flex items-center justify-between px-2">
            <span className="text-xs faint">Theme</span>
            <div className="flex gap-0.5">
              {(
                [
                  ['light', Sun],
                  ['dark', Moon],
                  ['system', Activity],
                ] as const
              ).map(([value, Icon]) => (
                <button
                  key={value}
                  onClick={() => setTheme(value)}
                  aria-label={`${value} theme`}
                  className={cn(
                    'grid h-7 w-7 place-items-center rounded-[4px] transition-colors',
                    theme === value
                      ? 'bg-[var(--surface)] text-[var(--accent)] ring-1 ring-[var(--border)]'
                      : 'faint hover:text-[var(--text)]',
                  )}
                >
                  <Icon size={13} />
                </button>
              ))}
            </div>
          </div>
        </div>
      </aside>

      {menuOpen && <div className="fixed inset-0 z-30 bg-[var(--backdrop)] lg:hidden" onClick={closeMenu} />}

      {/* Mobile header */}
      <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-[var(--border)] bg-[var(--bg)]/85 px-4 backdrop-blur lg:hidden">
        <Button
          variant="ghost"
          size="icon"
          ref={menuButton}
          aria-label="Open navigation"
          aria-controls="primary-navigation"
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen(true)}
        >
          <Menu size={18} />
        </Button>
        <img src={`${import.meta.env.BASE_URL}logo.svg`} alt="" className="h-6 w-6" />
        <span className="font-semibold">Dropkeep</span>
        <Button
          variant="ghost"
          size="icon"
          className="ml-auto"
          onClick={() => setPaletteOpen(true)}
          aria-label="Open command palette"
        >
          <Search size={18} />
        </Button>
      </header>

      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} theme={theme} setTheme={setTheme} />

      <main ref={main} tabIndex={-1} className="lg:pl-60">
        <div className="mx-auto w-full max-w-7xl px-4 py-6 sm:px-6 lg:px-8 lg:py-8">{children}</div>
      </main>
    </div>
  )
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string
  description?: string
  actions?: ReactNode
}) {
  return (
    <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div>
        <h1 className="text-[1.75rem] leading-tight tracking-[-0.03em]">{title}</h1>
        {description && <p className="mt-1 text-sm muted">{description}</p>}
      </div>
      {actions && <div className="flex max-w-full shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}
