export const ACRES_PER_HECTARE = 2.471053814671653
export const FEET_PER_METER = 3.280839895

export const area = (value: number) =>
  value.toLocaleString('en-US', { maximumFractionDigits: value < 100 ? 1 : 0 })

export const percent = (value: number) => (value < 0.05 ? '<0.1%' : `${value.toFixed(1)}%`)

export const signedArea = (value: number) => {
  const text = area(Math.abs(value))
  if (text === '0') return '0'
  return `${value < 0 ? '\u2212' : '+'}${text}`
}

export const day = (iso: string) =>
  new Date(iso).toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  })

const REGION_COLORS = ['#7a5195', '#e08e45', '#2f7f86', '#c2476a', '#8a9a2e', '#4f6fb5', '#a5673f']
export const regionColor = (index: number) => REGION_COLORS[index % REGION_COLORS.length]
