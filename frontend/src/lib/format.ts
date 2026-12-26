export function formatNumber(value: number): string {
  return value.toLocaleString('en-CA', { maximumFractionDigits: Math.abs(value) < 1 ? 4 : 2 })
}

/** 2500680 and '$M' -> '$2,500,680M'; 2.36 and '%' -> '2.36%' */
export function formatValue(value: number, unit = ''): string {
  return unit === '$M' ? `$${formatNumber(value)}M` : `${formatNumber(value)}${unit}`
}
