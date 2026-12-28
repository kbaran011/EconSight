import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { fetchValidation, type AccuracyResult, type ForecastMethod } from '../api/client'
import { Skeleton } from '../components/ui/skeleton'
import {
  CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'

const TARGET_LABEL: Record<string, string> = {
  cpi:               'CPI Index',
  unemployment_rate: 'Unemployment Rate (%)',
  overnight_rate:    'Overnight Rate (%)',
}
const METHOD_LABEL: Record<ForecastMethod, string> = {
  no_change: 'No change',
  trend:     'Last year’s trend continues',
  var:       'VAR',
  xgboost:   'XGBoost',
}
const isRule = (m: ForecastMethod) => m === 'no_change' || m === 'trend'
const ahead = (h: number) => `${h} month${h === 1 ? '' : 's'} ahead`
const monthName = (iso: string) =>
  new Date(iso).toLocaleDateString('en-CA', { month: 'long', year: 'numeric', timeZone: 'UTC' })

function verdict(s: AccuracyResult['scores'][number]) {
  if (s.improvement == null) return 'Simple rule'
  const better = s.improvement > 0 ? 'More accurate' : 'Less accurate'
  if (s.p_value == null) return better
  return s.p_value < 0.05 ? `${better}, a clear difference` : `${better}, but could be chance`
}

function Pill({ active, onClick, children }: { active: boolean; onClick: () => void; children: string }) {
  return (
    <button
      onClick={onClick}
      aria-pressed={active}
      className={`px-3 py-1 rounded-[6px] text-[12px] font-medium border transition-colors ${
        active
          ? 'bg-[var(--primary)] text-white border-transparent'
          : 'bg-[var(--surface-2)] text-[var(--text-secondary)] border-[var(--border)] hover:border-[var(--border-strong)]'
      }`}
    >
      {children}
    </button>
  )
}

export default function Validation() {
  const { data, isLoading, isError } = useQuery({ queryKey: ['validation'], queryFn: fetchValidation })
  const [target, setTarget] = useState('unemployment_rate')
  const [horizon, setHorizon] = useState(3)

  const result = data?.find(r => r.target === target && r.horizon_months === horizon) ?? data?.[0]
  const modelWins = data?.filter(r => !isRule(r.scores[0].model_type)) ?? []
  const clearWins = modelWins.filter(r => (r.scores[0].p_value ?? 1) < 0.05)
  const months = data?.flatMap(r => r.history.map(p => p.month)).sort() ?? []

  return (
    <div className="space-y-6">
      <div>
        <p className="section-label">Forecast Track Record</p>
        <h1 className="font-serif font-bold text-[28px] tracking-tight text-[var(--text-primary)]">Validation</h1>
        <p className="text-sm text-[var(--text-muted)] mt-0.5">Would these forecasts have been right in the past, and do they beat a simple guess?</p>
      </div>

      {isLoading ? <Skeleton className="h-64 w-full" /> : isError ? (
        <p className="text-red-500 text-sm">Failed to load validation results</p>
      ) : !data || !result ? (
        <p className="text-[var(--text-muted)] text-sm">No results yet. They appear after the next model run.</p>
      ) : (
        <>
          <div className="ed-card p-6">
            <p className="font-serif font-bold text-[20px] leading-snug text-[var(--text-primary)]">
              Simple rules were more accurate in {data.length - modelWins.length} of {data.length} tests.
            </p>
            <p className="text-sm text-[var(--text-secondary)] mt-2 max-w-3xl">
              {modelWins.length > 0 && <>
                A model came first for {modelWins.map(r =>
                  `${TARGET_LABEL[r.target].replace(' (%)', '').toLowerCase().replace('cpi', 'CPI')} ${ahead(r.horizon_months)}`,
                ).join(' and ')}.{' '}
                {clearWins.length === 0
                  ? 'Those leads are small enough to be chance.'
                  : `${clearWins.length} of ${modelWins.length} model leads are statistically significant.`}{' '}
              </>}
              Forecasts replayed for {monthName(months[0])} to {monthName(months[months.length - 1])}.
            </p>
          </div>

          <div className="flex flex-wrap gap-x-6 gap-y-2">
            <div className="flex flex-wrap gap-2">
              {[...new Set(data.map(r => r.target))].map(t => (
                <Pill key={t} active={t === result.target} onClick={() => setTarget(t)}>{TARGET_LABEL[t] ?? t}</Pill>
              ))}
            </div>
            <div className="flex flex-wrap gap-2">
              {[...new Set(data.map(r => r.horizon_months))].map(h => (
                <Pill key={h} active={h === result.horizon_months} onClick={() => setHorizon(h)}>{ahead(h)}</Pill>
              ))}
            </div>
          </div>

          <div className="ed-card p-6">
            <p className="section-label">What Was Forecast vs What Happened</p>
            <ResponsiveContainer width="100%" height={300}>
              <LineChart data={result.history} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--surface-2)" />
                <XAxis dataKey="month" tickFormatter={(m: string) => m.slice(0, 7)} minTickGap={40} tick={{ fontSize: 10, fill: 'var(--text-muted)', fontFamily: 'DM Mono, monospace' }} axisLine={false} tickLine={false} />
                <YAxis width={48} domain={['auto', 'auto']} tickFormatter={(v: number) => v.toFixed(1)} tick={{ fontSize: 10, fill: 'var(--text-muted)', fontFamily: 'DM Mono, monospace' }} axisLine={false} tickLine={false} />
                <Tooltip
                  labelFormatter={m => monthName(String(m))}
                  formatter={v => Number(v).toFixed(2)}
                  contentStyle={{ fontSize: 12, borderColor: 'var(--border)', borderRadius: 8 }}
                />
                <Legend iconType="plainline" iconSize={16} wrapperStyle={{ fontSize: 12, paddingTop: 12 }} />
                <Line dataKey="actual" name="Actual" stroke="#1a2a1a" strokeWidth={2.5} dot={false} isAnimationActive={false} />
                <Line dataKey="xgboost" name="XGBoost" stroke="#1a7a55" strokeWidth={1.75} dot={false} isAnimationActive={false} />
                <Line dataKey="var" name="VAR" stroke="#c9483a" strokeWidth={1.5} strokeDasharray="5 3" dot={false} isAnimationActive={false} />
                <Line dataKey={result.best_baseline} name={`Best simple rule: ${METHOD_LABEL[result.best_baseline].toLowerCase()}`} stroke="#8a7a60" strokeWidth={1.5} strokeDasharray="2 3" dot={false} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>

          <div className="ed-card overflow-hidden">
            <div className="px-6 py-4 border-b border-[var(--border)]">
              <p className="section-label mb-0">Average Miss, Most Accurate First ({result.history.length} forecasts each)</p>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead className="bg-[var(--surface-2)]">
                  <tr>
                    {['Method', 'Average miss', 'Error vs best simple rule', 'Result'].map(h => <th key={h} className="table-th">{h}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {result.scores.map((s, i) => (
                    <tr key={s.model_type} className={i % 2 === 0 ? '' : 'bg-[var(--surface-2)]/40'}>
                      <td className="table-td whitespace-nowrap font-medium text-[var(--text-primary)]">{METHOD_LABEL[s.model_type]}</td>
                      <td className="table-td">{s.average_miss.toFixed(3)}</td>
                      <td className="table-td whitespace-nowrap">
                        {s.improvement == null ? '—' : `${Math.abs(s.improvement * 100).toFixed(0)}% ${s.improvement > 0 ? 'smaller' : 'larger'}`}
                      </td>
                      <td className="table-td whitespace-nowrap text-[var(--text-secondary)]">{verdict(s)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="ed-card p-6">
            <p className="section-label">How the Test Works</p>
            <ul className="list-disc pl-5 space-y-1.5 text-sm text-[var(--text-secondary)] max-w-3xl">
              <li>For each past month, both models are refitted using only earlier data, then asked to forecast 1 and 3 months ahead.</li>
              <li>Every method is scored on the same months. Average miss is the mean absolute error, in the indicator’s own units.</li>
              <li>“Clear difference” means p &lt; 0.05 on a Diebold–Mariano test, corrected for small samples and overlapping forecasts.</li>
              <li>The data includes later revisions by Statistics Canada, so forecasts made at the time could have missed by a little more.</li>
            </ul>
          </div>
        </>
      )}
    </div>
  )
}
