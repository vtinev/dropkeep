/**
 * Minimal history-API router.
 *
 * Seven pages and one dynamic segment do not justify a routing library's
 * configuration surface; this is the whole thing.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { appUrl, routePath } from '@/lib/paths'

type RouterValue = {
  path: string
  navigate: (to: string, options?: { replace?: boolean }) => void
  params: Record<string, string>
  query: URLSearchParams
}

const RouterContext = createContext<RouterValue | null>(null)

export function RouterProvider({ children }: { children: ReactNode }) {
  const [path, setPath] = useState(() => routePath(window.location.pathname))
  const [search, setSearch] = useState(() => window.location.search)

  useEffect(() => {
    const onPop = () => {
      setPath(routePath(window.location.pathname))
      setSearch(window.location.search)
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  const navigate = useCallback((to: string, options?: { replace?: boolean }) => {
    const url = new URL(appUrl(to), window.location.origin)
    if (url.pathname === window.location.pathname && url.search === window.location.search) return
    window.history[options?.replace ? 'replaceState' : 'pushState'](
      {},
      '',
      url.pathname + url.search + url.hash,
    )
    setPath(routePath(url.pathname))
    setSearch(url.search)
    window.scrollTo({ top: 0 })
  }, [])

  const value = useMemo(
    () => ({ path, navigate, params: {}, query: new URLSearchParams(search) }),
    [path, navigate, search],
  )
  return <RouterContext.Provider value={value}>{children}</RouterContext.Provider>
}

export function useRouter(): RouterValue {
  const context = useContext(RouterContext)
  if (!context) throw new Error('useRouter must be used inside RouterProvider')
  return context
}

/** Matches '/product/:id' against the current path. */
export function useMatch(pattern: string): Record<string, string> | null {
  const { path } = useRouter()
  const patternParts = pattern.split('/').filter(Boolean)
  const pathParts = path.split('/').filter(Boolean)
  if (patternParts.length !== pathParts.length) return null

  const params: Record<string, string> = {}
  for (let i = 0; i < patternParts.length; i++) {
    const expected = patternParts[i]
    if (expected.startsWith(':')) {
      params[expected.slice(1)] = decodeURIComponent(pathParts[i])
    } else if (expected !== pathParts[i]) {
      return null
    }
  }
  return params
}

export function Link({
  to,
  children,
  className,
  onClick,
  'aria-current': ariaCurrent,
  'aria-label': ariaLabel,
}: {
  to: string
  children: ReactNode
  className?: string
  onClick?: () => void
  'aria-current'?: 'page'
  'aria-label'?: string
}) {
  const { navigate } = useRouter()
  return (
    <a
      href={appUrl(to)}
      aria-current={ariaCurrent}
      aria-label={ariaLabel}
      className={className}
      onClick={(event) => {
        // Let modified clicks open a new tab, as any link should.
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
        event.preventDefault()
        onClick?.()
        navigate(to)
      }}
    >
      {children}
    </a>
  )
}
