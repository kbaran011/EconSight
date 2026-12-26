import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { fetchIndicators } from '../api/client'
import type { IndicatorRow } from '../api/client'
import { formatNumber, formatValue } from '../lib/format'
import { Skeleton } from '../components/ui/skeleton'
import {
  LineChart, Line, XAxis, YAxis, Tooltip, CartesianGrid, ResponsiveContainer, ReferenceLine,
} from 'recharts'

const SERIES: { key: keyof IndicatorRow; label: string; unit: string; color: string }[] = [
  { key: 'gdp',               label: 'GDP',                unit: '$M', color: '#1a7a55' },
  { key: 'cpi_yoy',           label: 'CPI Inflation YoY', unit: '%',  color: '#1a7a55' },
  { key: 'cpi',               label: 'CPI Index',          unit: '',   color: '#1a7a55' },
  { key: 'unemployment_rate', label: 'Unemployment Rate',  unit: '%',  color: '#1a7a55' },
  { key: 'ippi',              label: 'IPPI',               unit: '',   color: '#1a7a55' },
  { key: 'overnight_rate',    label: 'Overnight Rate',     unit: '%',  color: '#1a7a55' },
  { key: 'cadusd',            label: 'CAD / USD',          unit: '',   color: '#1a7a55' },
  { key: 'bond_10yr',         label: '10-yr Bond Yield',   unit: '%',  color: '#1a7a55' },
  { key: 'yield_spread',      label: 'Yield Spread',       unit: 'pp', color: '#1a7a55' },
  { key: 'm2pp',              label: 'M2++ Money Supply',  unit: '$M', color: '#1a7a55' },
]

interface TooltipProps { active?: boolean; payload?: { value: number }[]; label?: string; unit?: string }
const CustomTooltip = ({ active, payload, label, unit }: TooltipProps) => {
  if (!active || !payload?.length) return null
  return (
    <div className="bg-white border border-[var(--border)] rounded-lg shadow-sm px-3 py-2 text-left">
      <p className="text-[11px] text-[var(--text-muted)] mb-1">{label}</p>
      <p className="font-serif font-bold text-[var(--text-primary)]">{formatValue(payload[0].value, unit)}</p>
    </div>
  )
}

export default function Indicators() {
  const [selectedKey, setSelectedKey] = useState<keyof IndicatorRow>('cpi_yoy')
  const { data, isLoading, isError } = useQuery({ queryKey: ['indicators'], queryFn: fetchIndicators })

  const series = SERIES.find(s => s.key === selectedKey)!
  const chartData = data?.map(row => ({
    date: row.period_date.slice(0, 7),
    value: row[selectedKey] != null ? +(row[selectedKey] as number).toFixed(4) : null,
  })).filter(d => d.value != null)

  // Series are published on different schedules, so use the latest readings that exist.
  const latest    = chartData?.at(-1)
  const previous  = chartData?.at(-2)
  const latestVal = latest?.value
  const change    = latestVal != null && previous?.value != null ? latestVal - previous.value : null

  return (
    <div className="space-y-6">
      <div>
        <p className="section-label">Data Explorer</p>
        <h1 className="text-2xl font-semibold text-slate-900">Economic Indicators</h1>
        <p className="text-sm text-slate-500 mt-0.5">Monthly macroeconomic series — Statistics Canada & Bank of Canada</p>
      </div>

      {/* Series selector */}
      <div className="flex flex-wrap gap-2">
        {SERIES.map(s => {
          const isActive = selectedKey === s.key
          return (
            <button
              key={s.key}
              onClick={() => setSelectedKey(s.key)}
              className={`px-3 py-1 rounded-[6px] text-[12px] font-medium border transition-colors ${
                isActive
                  ? 'bg-[var(--primary)] text-white border-transparent'
                  : 'bg-[var(--surface-2)] text-[var(--text-secondary)] border-[var(--border)] hover:border-[var(--border-strong)]'
              }`}
            >
              {s.label}
            </button>
          )
        })}
      </div>

      {/* Chart card */}
      <div className="ed-card p-6">
        <div className="flex items-start justify-between mb-5">
          <div>
            <p className="section-label">{series.label}</p>
            {latestVal != null && (
              <p className="text-3xl font-semibold text-slate-900">
                {formatValue(latestVal, series.unit)}
                <span className="ml-2 text-[12px] font-normal text-[var(--text-muted)]">{latest?.date}</span>
              </p>
            )}
            {change != null && (
              <p className="text-[12px] font-medium mt-0.5 text-[var(--text-muted)]">
                {change > 0 ? '▲' : change < 0 ? '▼' : '–'} {formatValue(Math.abs(change), series.unit)} since {previous?.date}
              </p>
            )}
          </div>
          <span className="text-[11px] font-medium text-slate-400 bg-slate-50 border border-slate-200 rounded px-2 py-1">
            {chartData?.length ?? 0} readings
          </span>
        </div>

        {isLoading ? <Skeleton className="h-56 w-full" /> : isError ? (
          <p className="text-red-500 text-sm">Failed to load data</p>
        ) : (
          <ResponsiveContainer width="100%" height={220}>
            <LineChart data={chartData} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke="var(--surface-2)" />
              <XAxis dataKey="date" tick={{ fontSize: 10, fill: 'var(--text-xmuted)', fontFamily: 'DM Mono, monospace' }} minTickGap={40} axisLine={false} tickLine={false} />
              <YAxis domain={['auto', 'auto']} width={72} tickFormatter={formatNumber} tick={{ fontSize: 10, fill: 'var(--text-xmuted)', fontFamily: 'DM Mono, monospace' }} axisLine={false} tickLine={false} />
              {selectedKey === 'yield_spread' && <ReferenceLine y={0} stroke="#e2e8f0" strokeDasharray="4 2" />}
              <Tooltip content={<CustomTooltip unit={series.unit} />} />
              <Line type="monotone" dataKey="value" stroke={series.color} strokeWidth={2} dot={false} />
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>

      {/* Data table */}
      <div className="ed-card overflow-hidden mt-6">
        <div className="px-6 py-4 border-b border-[var(--border)]">
          <p className="section-label mb-0">Historical Data</p>
        </div>
        {isLoading ? <div className="p-6"><Skeleton className="h-40 w-full" /></div> : data && (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead className="bg-[var(--surface-2)]">
                <tr>
                  <th className="table-th">Period</th>
                  {SERIES.map(s => <th key={s.key} className="table-th whitespace-nowrap">{s.label}</th>)}
                </tr>
              </thead>
              <tbody>
                {[...data].reverse().slice(0, 24).map((row, i) => (
                  <tr key={row.period_date} className={`hover:bg-[var(--surface-2)] transition-colors ${i % 2 === 0 ? '' : 'bg-[var(--surface-2)]/40'}`}>
                    <td className="table-td whitespace-nowrap font-medium text-[var(--text-primary)]">{row.period_date.slice(0, 7)}</td>
                    {SERIES.map(s => (
                      <td key={s.key} className="table-td">
                        {row[s.key] != null ? formatValue(row[s.key] as number, s.unit) : <span className="text-[var(--text-xmuted)]">—</span>}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
