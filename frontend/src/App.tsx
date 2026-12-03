import { Component, lazy, Suspense, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { KeyRound, Loader2 } from 'lucide-react'
import { Layout } from '@/components/Layout'
import { useMatch, useRouter } from '@/lib/router'
import { Button, EmptyState, Input } from '@/components/ui'
import { packsApi } from '@/lib/packs'
import { setRegionalFormat } from '@/lib/format'
import { api, ApiError, getToken, setToken, usesProxyAuth } from '@/lib/api'
import {
  reconcileBackgroundPush,
  backgroundPushEnabled,
  browserNotificationsEnabled,
  deliverNewNotifications,
} from '@/lib/pwa'
import { useQuery } from '@tanstack/react-query'
import { StoreKindGate } from '@/components/StoreKindGate'
import { SetupWizard } from '@/routes/SetupWizard'

const NotificationsPage = lazy(() =>
  import('@/routes/NotificationsPage').then((module) => ({ default: module.NotificationsPage })),
)
const ProductPage = lazy(() =>
  import('@/routes/ProductPage').then((module) => ({ default: module.ProductPage })),
)
const AnalyticsPage = lazy(() =>
  import('@/routes/AnalyticsPage').then((module) => ({ default: module.AnalyticsPage })),
)
const PropertyPage = lazy(() =>
  import('@/routes/PropertyPage').then((module) => ({ default: module.PropertyPage })),
)
const SearchPage = lazy(() =>
  import('@/routes/SearchPage').then((module) => ({ default: module.SearchPage })),
)
const SettingsPage = lazy(() =>
  import('@/routes/SettingsPage').then((module) => ({ default: module.SettingsPage })),
)
const SourcesPage = lazy(() =>
  import('@/routes/SourcesPage').then((module) => ({ default: module.SourcesPage })),
)
const WatchesPage = lazy(() =>
  import('@/routes/WatchesPage').then((module) => ({ default: module.WatchesPage })),
)
const PromotionsPage = lazy(() =>
  import('@/routes/PromotionsPage').then((module) => ({ default: module.PromotionsPage })),
)
const DealsPage = lazy(() => import('@/routes/DealsPage').then((module) => ({ default: module.DealsPage })))
const ListsPage = lazy(() => import('@/routes/ListsPage').then((module) => ({ default: module.ListsPage })))

export default function App() {
  const [authState, setAuthState] = useState<'checking' | 'authorised' | 'required' | 'unavailable'>(() =>
    usesProxyAuth || getToken() ? 'checking' : 'required',
  )
  const { path, query, navigate } = useRouter()
  const [formatRevision, setFormatRevision] = useState(0)
  useEffect(() => {
    const update = () => setFormatRevision((value) => value + 1)
    window.addEventListener('pricewatch:regional', update)
    return () => window.removeEventListener('pricewatch:regional', update)
  }, [])
  const product = useMatch('/product/:id')

  useEffect(() => {
    const reject = () => setAuthState('required')
    window.addEventListener('pricewatch:unauthorized', reject)
    return () => window.removeEventListener('pricewatch:unauthorized', reject)
  }, [])

  useEffect(() => {
    if (authState !== 'checking') return
    let active = true
    api
      .sources({ enabled: true })
      .then(async (sources) => {
        const regional = await packsApi.regional().catch(() => null)
        if (!active) return
        if (regional) setRegionalFormat(regional)
        setAuthState('authorised')
        // Only an explicit "not yet" opens the wizard, never a failed request.
        if (regional?.setup_complete === false) navigate('/setup', { replace: true })
        else if (!sources.length && path === '/') navigate('/sources')
      })
      .catch((error: unknown) => {
        if (active)
          setAuthState(error instanceof ApiError && error.status === 401 ? 'required' : 'unavailable')
      })
    return () => {
      active = false
    }
  }, [authState, navigate, path])

  useEffect(() => {
    const titles: Record<string, string> = {
      '/': 'Search prices',
      '/watches': 'Saved watches',
      '/notifications': 'Alert inbox',
      '/sources': 'Source health',
      '/property': 'Property search',
      '/analytics': 'Price analytics',
      '/deals': 'Recent deals',
      '/promotions': 'Store promotions',
      '/lists': 'Shopping lists',
      '/settings': 'Settings',
      '/setup': 'Set up',
    }
    document.title = `${product ? 'Product details' : (titles[path] ?? 'Page not found')} · PriceWatch`
  }, [path, product])

  if (authState === 'checking') {
    return (
      <main className="grid min-h-dvh place-items-center">
        <Loader2 className="animate-spin faint" aria-label="Connecting to PriceWatch" />
      </main>
    )
  }
  if (authState === 'unavailable' || (usesProxyAuth && authState === 'required')) {
    return (
      <main className="grid min-h-dvh place-items-center px-4">
        <section className="surface w-full max-w-md p-6 sm:p-8">
          <h1 className="text-2xl font-semibold tracking-tight">
            {authState === 'required' ? 'Sign in again' : 'Could not connect to PriceWatch'}
          </h1>
          <p role="alert" className="mt-2 text-sm muted">
            {authState === 'required'
              ? 'Your session with the sign-in proxy has ended. Sign in again, then reload this page.'
              : 'The connection was interrupted or the service is still starting. Try again shortly.'}
          </p>
          <Button className="mt-4" onClick={() => setAuthState('checking')}>
            Try again
          </Button>
          {usesProxyAuth && authState === 'required' && import.meta.env.VITE_PROXY_LOGIN_URL && (
            <a
              className="mt-4 block underline"
              href={import.meta.env.VITE_PROXY_LOGIN_URL}
              target="_blank"
              rel="noopener noreferrer"
            >
              Open sign-in page
            </a>
          )}
        </section>
      </main>
    )
  }
  if (authState === 'required') return <AccessScreen onConnect={() => setAuthState('checking')} />
  if (path === '/setup') return <SetupWizard />

  let page
  if (product) page = <ProductPage id={Number(product.id)} />
  else if (path === '/') page = <SearchPage key={query.get('q') ?? ''} />
  else if (path === '/notifications') page = <NotificationsPage />
  else if (path === '/watches') page = <WatchesPage key={query.get('new') ?? ''} />
  else if (path === '/sources') page = <SourcesPage />
  else if (path === '/property')
    page = (
      <StoreKindGate path={path}>
        <PropertyPage />
      </StoreKindGate>
    )
  else if (path === '/analytics') page = <AnalyticsPage />
  else if (path === '/deals') page = <DealsPage />
  else if (path === '/promotions')
    page = (
      <StoreKindGate path={path}>
        <PromotionsPage />
      </StoreKindGate>
    )
  else if (path === '/lists') page = <ListsPage />
  else if (path === '/settings') page = <SettingsPage />
  else page = <EmptyState title="Page not found" description="This section has not been built yet." />

  return (
    <>
      <BrowserNotificationBridge />
      <Layout key={formatRevision}>
        <PageErrorBoundary key={path}>
          <Suspense fallback={<div className="surface h-48 animate-pulse" aria-label="Loading page" />}>
            {page}
          </Suspense>
        </PageErrorBoundary>
      </Layout>
    </>
  )
}

class PageErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  componentDidCatch(error: Error) {
    console.error('PriceWatch page crashed', error)
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div className="surface mx-auto max-w-2xl p-6">
        <h1 className="text-lg font-semibold">This page could not be displayed</h1>
        <p className="mt-2 text-sm muted">
          {this.state.error.message || 'An unexpected interface error occurred.'}
        </p>
        <Button className="mt-4" onClick={() => location.reload()}>
          Reload PriceWatch
        </Button>
      </div>
    )
  }
}

function BrowserNotificationBridge() {
  const [enabled, setEnabled] = useState(() => browserNotificationsEnabled() && !backgroundPushEnabled())
  useEffect(() => {
    const update = () => setEnabled(browserNotificationsEnabled() && !backgroundPushEnabled())
    const reconcile = () => {
      void reconcileBackgroundPush().catch(() => undefined)
    }
    reconcile()
    window.addEventListener('focus', reconcile)
    window.addEventListener('pricewatch:notification-setting', update)
    return () => {
      window.removeEventListener('pricewatch:notification-setting', update)
      window.removeEventListener('focus', reconcile)
    }
  }, [])
  const notifications = useQuery({
    queryKey: ['browser-notifications'],
    queryFn: () => api.notifications({ limit: 20, browser: true }),
    enabled,
    refetchInterval: enabled ? 45_000 : false,
  })
  useEffect(() => {
    if (notifications.data) deliverNewNotifications(notifications.data)
  }, [notifications.data])
  return null
}

function AccessScreen({ onConnect }: { onConnect: () => void }) {
  const [value, setValue] = useState(getToken)
  const [connecting, setConnecting] = useState(false)
  const [error, setError] = useState('')
  return (
    <main className="grid min-h-dvh place-items-center px-4">
      <form
        className="surface w-full max-w-md p-6 sm:p-8"
        onSubmit={async (event) => {
          event.preventDefault()
          setConnecting(true)
          setError('')
          try {
            // A one-time setup code can be exchanged; existing API tokens still work.
            try {
              setToken((await packsApi.pair(value)).token)
            } catch {
              setToken(value)
            }
            await api.sources({ enabled: true })
            onConnect()
          } catch (cause) {
            setError(cause instanceof Error ? cause.message : 'Could not connect to PriceWatch')
          } finally {
            setConnecting(false)
          }
        }}
      >
        <img src={`${import.meta.env.BASE_URL}logo.svg`} alt="" className="mb-5 h-11 w-11" />
        <h1 className="text-2xl font-semibold tracking-tight">Connect to PriceWatch</h1>
        <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm">
          <li>
            Find the pairing code in the terminal where PriceWatch started, or run{' '}
            <code>docker compose logs pricewatch</code>.
          </li>
          <li>Enter it below within 10 minutes. An existing API token also works.</li>
          <li>
            For a new code, run <code>docker compose exec pricewatch pricewatch pair</code> (without Docker:{' '}
            <code>pricewatch pair</code>).
          </li>
        </ol>
        <label className="mt-6 block space-y-1.5">
          <span className="text-sm font-medium">Pairing code or API token</span>
          <div className="relative">
            <KeyRound className="absolute left-3 top-1/2 -translate-y-1/2 faint" size={15} />
            <Input
              type="password"
              value={value}
              onChange={(event) => setValue(event.target.value)}
              className="pl-9"
              autoFocus
              required
            />
          </div>
        </label>
        {error && (
          <p role="alert" className="mt-3 text-sm text-[var(--color-up)]">
            {error}
          </p>
        )}
        <Button
          type="submit"
          variant="primary"
          className="mt-4 w-full"
          loading={connecting}
          disabled={!value.trim()}
        >
          Connect
        </Button>
      </form>
    </main>
  )
}
