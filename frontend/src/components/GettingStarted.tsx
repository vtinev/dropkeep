import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { CheckCircle2, Circle, X } from 'lucide-react'
import { Button } from './ui'
import { api } from '@/lib/api'
import { packsApi } from '@/lib/packs'
import { useRouter } from '@/lib/router'

const HIDDEN_KEY = 'pricewatch.gettingStartedHidden'
export const SEARCH_INPUT_ID = 'product-search'

function readHidden(): boolean {
  try {
    return localStorage.getItem(HIDDEN_KEY) === '1'
  } catch {
    return false
  }
}

type Step = { title: string; description: string; done: boolean; action: string; run: () => void }

/** Three steps from an empty installation to a first tracked product. */
export function GettingStarted() {
  const { navigate } = useRouter()
  const [hidden, setHidden] = useState(readHidden)
  const regional = useQuery({ queryKey: ['regional'], queryFn: packsApi.regional })
  const sources = useQuery({ queryKey: ['sources-health'], queryFn: api.sourcesHealth })
  const watches = useQuery({ queryKey: ['watches'], queryFn: () => api.watches() })
  if (hidden || !regional.data || !sources.data || !watches.data) return null

  const steps: Step[] = [
    {
      title: 'Set your region',
      description: 'Choose how dates and prices are shown and when alerts may arrive.',
      done: regional.data.configured,
      action: 'Set region',
      run: () => navigate('/sources'),
    },
    {
      title: 'Add stores',
      description: 'Install a source pack, import a file someone shared, or add a store yourself.',
      done: sources.data.length > 0,
      action: 'Add stores',
      run: () => navigate('/sources'),
    },
    {
      title: 'Track something',
      description: 'Search for a product, then track it or the search itself.',
      done: watches.data.length > 0,
      action: 'Search',
      run: () => document.getElementById(SEARCH_INPUT_ID)?.focus(),
    },
  ]
  if (steps.every((step) => step.done)) return null
  const next = steps.find((step) => !step.done)

  const hide = () => {
    try {
      localStorage.setItem(HIDDEN_KEY, '1')
    } catch {
      /* Hiding still works for this visit. */
    }
    setHidden(true)
  }

  return (
    <section className="surface mb-6 p-4 sm:p-5" aria-labelledby="getting-started-title">
      <div className="mb-3 flex items-start justify-between gap-3">
        <div>
          <h2 id="getting-started-title" className="font-semibold">
            Getting started
          </h2>
          <p className="text-sm muted">Three steps to your first price alert.</p>
        </div>
        <Button size="sm" variant="ghost" onClick={hide} aria-label="Hide getting started">
          <X size={14} /> Hide
        </Button>
      </div>
      <ol className="space-y-3">
        {steps.map((step) => (
          <li key={step.title} className="flex items-start gap-3">
            {step.done ? (
              <CheckCircle2 size={18} className="mt-0.5 shrink-0 text-[var(--color-down)]" aria-hidden />
            ) : (
              <Circle size={18} className="mt-0.5 shrink-0 faint" aria-hidden />
            )}
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium">
                {step.title}
                <span className="sr-only">{step.done ? ' (done)' : ' (to do)'}</span>
              </p>
              <p className="text-xs muted">{step.description}</p>
            </div>
            {step === next && (
              <Button size="sm" variant="primary" onClick={step.run}>
                {step.action}
              </Button>
            )}
          </li>
        ))}
      </ol>
    </section>
  )
}
