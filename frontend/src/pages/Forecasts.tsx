import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { fetchForecasts } from '../api/client'
import { Skeleton } from '../components/ui/skeleton'
import {
  ComposedChart, Line, Area, XAxis, YAxis, Tooltip,
  CartesianGrid, ResponsiveContainer, Legend,
} from 'recharts'

const TARGET_LABEL: Record<string, string> = {
  cpi:               'CPI Index',
  unemployment_rate: 'Unemployment Rate (%)',
  overnight_rate:    'Overnight Rate (%)',
}
const MODEL_LABEL: Record<string, string> = { var: 'VAR', xgboost: 'XGBoost' }

interface TooltipEntry { name: string; value: number | number[] | null }
interface TooltipProps { active?: boolean; payload?: TooltipEntry[]; label?: string }
const CustomTooltip = ({ active, payload, label }: TooltipProps) => {
  if (!active || !payload?.length) return null
  return (
    <div className="bg-white border border-[var(--border)] rounded-lg shadow-sm px-3 py-2 text-left min-w-[140px]">
      <p className="text-[11px] text-[var(--text-muted)] mb-2">{label}</p>
      {payload.map((p) => p.value != null && (
        <div key={p.name} className="flex justify-between gap-4 text-[12px]">
          <span className="text-[var(--text-muted)]">{p.name}</span>
          <span className="font-serif font-bold text-[var(--text-primary)]">{Array.isArray(p.value) ? p.value.map(v => v.toFixed(2)).join('–') : p.value.toFixed(2)}</span>
        </div>
      ))}
    </div>
  )
}

export default function Forecasts() {
  const { data, isLoading, isError } = useQuery({ queryKey: ['forecasts'], queryFn: fetchForecasts })

  const targets = [...new Set(data?.map(f => f.target) ?? [])]
  const [target, setTarget] = useState('')
  const activeTarget = target || targets[0] || ''

  const rows = data?.filter(f => f.target === activeTarget) ?? []

  const horizons = [...new Set(rows.map(f => f.horizon_months))].sort((a, b) => a - b)
  const xgbAt = (h: number) => rows.find(f => f.horizon_months === h && f.model_type === 'xgboost')
  const varAt = (h: number) => rows.find(f => f.horizon_months === h && f.model_type === 'var')

  const chartData = horizons.map(h => {
    const xgb = xgbAt(h)
    return {
      date:    (xgb ?? varAt(h))?.period_date.slice(0, 7),
      XGBoost: xgb?.point_forecast ?? null,
      VAR:     varAt(h)?.point_forecast ?? null,
      Range:   xgb?.p10 != null && xgb.p90 != null ? [xgb.p10, xgb.p90] : null,
    }
  })

  const hasInterval = chartData.some(d => d.Range != null)
  const headline = xgbAt(horizons.at(-1) ?? 0)

  return (
    <div className="space-y-6">
      <div>
        <p className="section-label">Econometric Projections</p>
        <h1 className="font-serif font-bold text-[28px] tracking-tight text-[var(--text-primary)]">Forecasts</h1>
        <p className="text-sm text-[var(--text-muted)] mt-0.5">VAR and XGBoost forecasts, 1 and 3 months ahead. The P10–P90 range reflects how far past XGBoost forecasts missed.</p>
      </div>

      {/* Target selector */}
      {targets.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {targets.map(t => {
            const isActive = activeTarget === t
            return (
              <button
                key={t}
                onClick={() => setTarget(t)}
                className={`px-3 py-1 rounded-[6px] text-[12px] font-medium border transition-colors ${
                  isActive
                    ? 'bg-[var(--primary)] text-white border-transparent'
                    : 'bg-[var(--surface-2)] text-[var(--text-secondary)] border-[var(--border)] hover:border-[var(--border-strong)]'
                }`}
              >
                {TARGET_LABEL[t] ?? t}
              </button>
            )
          })}
        </div>
      )}

      {/* Summary stats */}
      {headline && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          {[
            { label: 'XGBoost Forecast', value: headline.point_forecast.toFixed(2) },
            { label: 'P10',              value: headline.p10?.toFixed(2) ?? '—' },
            { label: 'P90',              value: headline.p90?.toFixed(2) ?? '—' },
            { label: 'Forecast Month',   value: headline.period_date.slice(0, 7) },
          ].map(s => (
            <div key={s.label} className="ed-card p-4">
              <p className="stat-label">{s.label}</p>
              <p className="stat-value text-base">{s.value}</p>
            </div>
          ))}
        </div>
      )}

      {/* Chart */}
      <div className="ed-card p-6">
        <div className="flex items-start justify-between gap-4 mb-2">
          <p className="section-label mb-0">{TARGET_LABEL[activeTarget] ?? activeTarget} — 1 and 3 Months Ahead</p>
        </div>
        {isLoading ? <Skeleton className="h-64 w-full" /> : isError ? (
          <p className="text-red-500 text-sm">Failed to load forecasts</p>
        ) : chartData.length === 0 ? (
          <p className="text-[var(--text-muted)] text-sm">No forecast data available</p>
        ) : (
          <ResponsiveContainer width="100%" height={250}>
            <ComposedChart data={chartData} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke="var(--surface-2)" />
              <XAxis dataKey="date" tick={{ fontSize: 10, fill: 'var(--text-xmuted)', fontFamily: 'DM Mono, monospace' }} axisLine={false} tickLine={false} />
              <YAxis width={48} domain={['auto', 'auto']} tickFormatter={(v: number) => v.toFixed(1)} tick={{ fontSize: 10, fill: 'var(--text-xmuted)', fontFamily: 'DM Mono, monospace' }} axisLine={false} tickLine={false} />
              <Tooltip content={<CustomTooltip />} />
              <Legend iconType="plainline" iconSize={16} wrapperStyle={{ fontSize: 12, paddingTop: 12 }} />
              {hasInterval && <Area type="monotone" dataKey="Range" fill="#1a7a55" fillOpacity={0.12} stroke="none" name="P10–P90" />}
              <Line type="monotone" dataKey="XGBoost" stroke="#1a7a55" strokeWidth={2} dot={{ r: 3 }} />
              <Line type="monotone" dataKey="VAR" stroke="#c9483a" strokeWidth={1.5} strokeDasharray="5 3" dot={{ r: 3 }} />
            </ComposedChart>
          </ResponsiveContainer>
        )}
      </div>

      {/* Detail table */}
      {rows.length > 0 && (
        <div className="ed-card overflow-hidden mt-6">
          <div className="px-6 py-4 border-b border-[var(--border)]">
            <p className="section-label mb-0">Forecast Detail</p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead className="bg-[var(--surface-2)]">
                <tr>
                  {['Period', 'Horizon', 'Model', 'Forecast', 'P10', 'P90', 'Base', 'Upside', 'Downside'].map(h => (
                    <th key={h} className="table-th">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((f, i) => (
                  <tr key={i} className={`hover:bg-[var(--surface-2)] transition-colors ${i % 2 === 0 ? '' : 'bg-[var(--surface-2)]/40'}`}>
                    <td className="table-td whitespace-nowrap font-medium text-[var(--text-primary)]">{f.period_date.slice(0, 7)}</td>
                    <td className="table-td">{f.horizon_months} mo</td>
                    <td className="table-td text-[var(--text-muted)]">{MODEL_LABEL[f.model_type] ?? f.model_type}</td>
                    <td className="table-td font-medium">{f.point_forecast.toFixed(2)}</td>
                    <td className="table-td text-[var(--text-secondary)]">{f.p10?.toFixed(2) ?? '—'}</td>
                    <td className="table-td text-[var(--text-secondary)]">{f.p90?.toFixed(2) ?? '—'}</td>
                    <td className="table-td text-amber-600">{f.scenario_base?.toFixed(2) ?? '—'}</td>
                    <td className="table-td text-emerald-600">{f.scenario_upside?.toFixed(2) ?? '—'}</td>
                    <td className="table-td text-red-500">{f.scenario_downside?.toFixed(2) ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
