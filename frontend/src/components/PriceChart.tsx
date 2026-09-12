/**
 * Price history charts.
 *
 * One y-axis only, ever: EUR is the single measure. Where a second measure
 * exists (price vs €/m²) it gets its own chart rather than a second axis.
 */
import { useEffect, useMemo, useState } from 'react'
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import type { ProductHistory, PricePoint } from '@/lib/api'
import { buildColorMap, cn, dateLabel, money } from '@/lib/format'
import { EmptyState } from '@/components/ui'
import { LineChart as LineChartIcon } from 'lucide-react'

function useDarkMode() {
  const [dark, setDark] = useState(() => {
    const attr = document.documentElement.getAttribute('data-theme')
    if (attr) return attr === 'dark'
    return window.matchMedia('(prefers-color-scheme: dark)').matches
  })
  useEffect(() => {
    const media = window.matchMedia('(prefers-color-scheme: dark)')
    const update = () => {
      const attr = document.documentElement.getAttribute('data-theme')
      setDark(attr ? attr === 'dark' : media.matches)
    }
    media.addEventListener('change', update)
    const observer = new MutationObserver(update)
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => {
      media.removeEventListener('change', update)
      observer.disconnect()
    }
  }, [])
  return dark
}

const axisStyle = { fontSize: 11, fill: 'var(--text-faint)' }

function ChartTooltip({
  active,
  payload,
  label,
  suffix = '',
}: {
  active?: boolean
  payload?: any[]
  label?: string
  suffix?: string
}) {
  if (!active || !payload?.length) return null
  const rows = payload.filter((entry) => entry.value !== null && entry.value !== undefined)
  if (!rows.length) return null
  return (
    <div className="surface px-3 py-2 text-xs shadow-[var(--shadow-pop)]">
      <p className="mb-1 font-medium">{label ? dateLabel(String(label)) : ''}</p>
      <div className="space-y-0.5">
        {rows.map((entry) => (
          <div key={entry.dataKey} className="flex items-center gap-2">
            <span
              className="h-2 w-2 shrink-0 rounded-full ring-2 ring-[var(--surface)]"
              style={{ background: entry.color }}
            />
            <span className="muted">{entry.name}</span>
            <span className="ml-auto font-medium tnum">
              {money(entry.value)}
              {suffix}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}

function Legend({
  items,
  hidden,
  onToggle,
}: {
  items: { key: string; label: string; color: string }[]
  hidden: Set<string>
  onToggle: (key: string) => void
}) {
  if (items.length < 2) return null
  return (
    <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1.5">
      {items.map((item) => (
        <button
          key={item.key}
          onClick={() => onToggle(item.key)}
          className={cn(
            'flex items-center gap-1.5 text-xs transition-opacity',
            hidden.has(item.key) ? 'opacity-35' : 'opacity-100',
          )}
        >
          <span
            className="h-2.5 w-2.5 rounded-full ring-2 ring-[var(--surface)]"
            style={{ background: item.color }}
          />
          <span className="muted">{item.label}</span>
        </button>
      ))}
    </div>
  )
}

/** Merge per-source series into one row per timestamp for a shared x-axis. */
function mergeSeries(history: ProductHistory) {
  const byTime = new Map<string, Record<string, number | string>>()
  for (const series of history.series) {
    for (const point of series.points) {
      const key = point.t.slice(0, 10)
      const row = byTime.get(key) ?? { t: key }
      // Several observations in one day: the last one wins.
      row[series.slug] = point.price
      byTime.set(key, row)
    }
  }
  return [...byTime.values()].sort((a, b) => String(a.t).localeCompare(String(b.t)))
}

export function ProductPriceChart({ history }: { history: ProductHistory }) {
  const dark = useDarkMode()
  const [hidden, setHidden] = useState<Set<string>>(new Set())

  const allSlugs = useMemo(() => history.series.map((s) => s.slug), [history])
  const colors = useMemo(() => buildColorMap(allSlugs, dark), [allSlugs, dark])
  const data = useMemo(() => mergeSeries(history), [history])

  if (!data.length) {
    return (
      <EmptyState
        icon={<LineChartIcon size={24} />}
        title="No price history yet"
        description="History builds up as the scheduler re-checks this product. Come back after the next run."
      />
    )
  }

  const legendItems = history.series.map((series) => ({
    key: series.slug,
    label: series.source,
    color: colors[series.slug],
  }))

  return (
    <div>
      <div className="h-72 w-full">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 4 }}>
            <CartesianGrid stroke="var(--border)" strokeDasharray="2 4" vertical={false} />
            <XAxis
              dataKey="t"
              tick={axisStyle}
              tickLine={false}
              axisLine={{ stroke: 'var(--border)' }}
              tickFormatter={dateLabel}
              minTickGap={32}
            />
            <YAxis
              tick={axisStyle}
              tickLine={false}
              axisLine={false}
              width={62}
              tickFormatter={(value) => money(value, true)}
              domain={['auto', 'auto']}
            />
            <Tooltip
              content={<ChartTooltip />}
              cursor={{ stroke: 'var(--border-strong)', strokeWidth: 1 }}
            />
            {history.stats.min != null && (
              <ReferenceLine
                y={history.stats.min}
                stroke="var(--color-down)"
                strokeDasharray="4 4"
                strokeWidth={1}
                label={{
                  value: `low ${money(history.stats.min, true)}`,
                  position: 'insideBottomLeft',
                  fill: 'var(--text-faint)',
                  fontSize: 10,
                }}
              />
            )}
            {history.series
              .filter((series) => !hidden.has(series.slug))
              .map((series) => (
                <Line
                  key={series.slug}
                  type="stepAfter"
                  dataKey={series.slug}
                  name={series.source}
                  stroke={colors[series.slug]}
                  strokeWidth={2}
                  dot={false}
                  activeDot={{ r: 4, strokeWidth: 2, stroke: 'var(--surface)' }}
                  connectNulls
                  isAnimationActive={false}
                />
              ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
      <Legend
        items={legendItems}
        hidden={hidden}
        onToggle={(key) =>
          setHidden((prev) => {
            const next = new Set(prev)
            if (next.has(key)) next.delete(key)
            else next.add(key)
            return next
          })
        }
      />
    </div>
  )
}

/** Single-series area chart — used for one listing's own price history. */
export function SimplePriceChart({ points, height = 200 }: { points: PricePoint[]; height?: number }) {
  const dark = useDarkMode()
  if (points.length < 2) {
    return (
      <p className="py-6 text-center text-sm faint">
        Not enough history yet — one observation so far.
      </p>
    )
  }
  const color = dark ? '#3987e5' : '#2a78d6'
  const data = points.map((point) => ({ t: point.t.slice(0, 10), price: point.price }))

  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
          <defs>
            <linearGradient id="fill-price" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.18} />
              <stop offset="100%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid stroke="var(--border)" strokeDasharray="2 4" vertical={false} />
          <XAxis
            dataKey="t"
            tick={axisStyle}
            tickLine={false}
            axisLine={{ stroke: 'var(--border)' }}
            tickFormatter={dateLabel}
            minTickGap={28}
          />
          <YAxis
            tick={axisStyle}
            tickLine={false}
            axisLine={false}
            width={58}
            tickFormatter={(value) => money(value, true)}
            domain={['auto', 'auto']}
          />
          <Tooltip content={<ChartTooltip />} cursor={{ stroke: 'var(--border-strong)' }} />
          <Area
            type="stepAfter"
            dataKey="price"
            name="Price"
            stroke={color}
            strokeWidth={2}
            fill="url(#fill-price)"
            isAnimationActive={false}
            activeDot={{ r: 4, strokeWidth: 2, stroke: 'var(--surface)' }}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}

export function TrendChart({
  points,
  dataKey,
  label,
  suffix = '',
  height = 260,
}: {
  points: Record<string, any>[]
  dataKey: string
  label: string
  suffix?: string
  height?: number
}) {
  const dark = useDarkMode()
  if (!points.length) {
    return (
      <EmptyState
        icon={<LineChartIcon size={22} />}
        title="Not enough data yet"
        description="Trends appear once listings have been collected over time."
      />
    )
  }
  const color = dark ? '#3987e5' : '#2a78d6'
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={points} margin={{ top: 8, right: 12, bottom: 0, left: 4 }}>
          <CartesianGrid stroke="var(--border)" strokeDasharray="2 4" vertical={false} />
          <XAxis dataKey="t" tick={axisStyle} tickLine={false} axisLine={{ stroke: 'var(--border)' }} minTickGap={28} />
          <YAxis
            tick={axisStyle}
            tickLine={false}
            axisLine={false}
            width={64}
            tickFormatter={(value) => money(value, true)}
          />
          <Tooltip content={<ChartTooltip suffix={suffix} />} cursor={{ stroke: 'var(--border-strong)' }} />
          <Line
            type="monotone"
            dataKey={dataKey}
            name={label}
            stroke={color}
            strokeWidth={2}
            dot={{ r: 2.5, strokeWidth: 0, fill: color }}
            activeDot={{ r: 4.5, strokeWidth: 2, stroke: 'var(--surface)' }}
            connectNulls
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}

/** Horizontal magnitude comparison — median €/m² by district. */
export function DistrictBars({
  data,
  height = 320,
}: {
  data: { district: string; median_price_per_m2: number; count: number }[]
  height?: number
}) {
  const dark = useDarkMode()
  if (!data.length) {
    return <EmptyState title="No district data yet" description="Collect some property listings first." />
  }
  const color = dark ? '#3987e5' : '#2a78d6'
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} layout="vertical" margin={{ top: 4, right: 56, bottom: 4, left: 4 }}>
          <CartesianGrid stroke="var(--border)" strokeDasharray="2 4" horizontal={false} />
          <XAxis type="number" tick={axisStyle} tickLine={false} axisLine={false} tickFormatter={(v) => money(v, true)} />
          <YAxis
            type="category"
            dataKey="district"
            tick={axisStyle}
            tickLine={false}
            axisLine={false}
            width={110}
          />
          <Tooltip content={<ChartTooltip suffix="/m²" />} cursor={{ fill: 'var(--surface-hover)' }} />
          <Bar
            dataKey="median_price_per_m2"
            name="Median €/m²"
            fill={color}
            radius={[0, 4, 4, 0]}
            barSize={14}
            isAnimationActive={false}
            label={{
              position: 'right',
              fontSize: 11,
              fill: 'var(--text-muted)',
              formatter: (value) => money(typeof value === 'number' ? value : Number(value), true),
            }}
          />
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

export function Sparkline({ points, width = 88, height = 26 }: { points: PricePoint[]; width?: number; height?: number }) {
  const dark = useDarkMode()
  if (points.length < 2) return null
  const values = points.map((p) => p.price)
  const min = Math.min(...values)
  const max = Math.max(...values)
  const span = max - min || 1
  const step = width / (values.length - 1)
  const path = values
    .map((value, index) => `${index === 0 ? 'M' : 'L'}${(index * step).toFixed(1)},${(height - ((value - min) / span) * height).toFixed(1)}`)
    .join(' ')
  const falling = values[values.length - 1] < values[0]
  return (
    <svg width={width} height={height} className="overflow-visible" aria-hidden>
      <path
        d={path}
        fill="none"
        strokeWidth={1.75}
        stroke={falling ? 'var(--color-down)' : dark ? '#3987e5' : '#2a78d6'}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}
