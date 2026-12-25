import { type ReactNode, useState } from 'react'
import type { SeriesItem } from './api'
import { percent } from './format'

interface Props {
  years: number[]
  items: SeriesItem[]
  heading: string
  label: string
  /** End the axis just above the data instead of at 100%. */
  fit?: boolean
  year: number
  onYear: (year: number) => void
  summary?: (index: number) => ReactNode
}

export function TimeChart(props: Props) {
  const { years, items, heading, label, fit, year, onYear, summary } = props
  const [hover, setHover] = useState<number | null>(null)
  const peak = Math.max(...years.map((_, i) => items.reduce((sum, s) => sum + s.percent[i], 0)))
  const limit = fit ? ([1, 2, 5, 10, 20, 40, 60, 80].find((n) => n >= peak) ?? 100) : 100
  const first = years[0]
  const span = Math.max(1, years[years.length - 1] - first)
  const x = (value: number) => ((value - first) / span) * 100
  const nearest = (value: number) =>
    years.reduce((best, y) => (Math.abs(y - value) < Math.abs(best - value) ? y : best))
  const shown = nearest(hover ?? year)
  const index = years.indexOf(shown)

  const base = years.map(() => 0)
  const shapes = items.map((item) => {
    const lower = years.map((y, i) => `${x(y)},${100 - (base[i] / limit) * 100}`)
    item.percent.forEach((value, i) => (base[i] += value))
    const upper = years.map((y, i) => `${x(y)},${100 - (base[i] / limit) * 100}`)
    return { name: item.name, color: item.color, points: [...upper, ...lower.reverse()].join(' ') }
  })

  const pick = (e: React.PointerEvent) => {
    const box = e.currentTarget.getBoundingClientRect()
    return nearest(first + ((e.clientX - box.left) / box.width) * span)
  }
  return (
    <>
      {summary?.(index)}
      {fit && <p className="hint">The top of the graph is {limit}% of the mapped area.</p>}
      <svg
        className="time-chart"
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        role="img"
        aria-label={`${label} by year`}
        onPointerMove={(e) => setHover(pick(e))}
        onPointerLeave={() => setHover(null)}
        onPointerUp={(e) => onYear(pick(e))}
      >
        {shapes.map((s) => <polygon key={s.name} points={s.points} fill={s.color} />)}
        <line x1={x(shown)} x2={x(shown)} y1="0" y2="100" />
      </svg>
      <div className="axis" aria-hidden="true">
        <span>{first}</span>
        <span>{years[years.length - 1]}</span>
      </div>
      <p className="hint">Select a year on the graph to show it on the map.</p>
      <table>
        <thead>
          <tr>
            <th scope="col">{heading}</th>
            <th scope="col" className="n">{shown}</th>
          </tr>
        </thead>
        <tbody>
          {items.map((i) => (
            <tr key={i.name}>
              <td>
                <i className="swatch" style={{ background: i.color }} />
                {i.name}
              </td>
              <td className="n">{i.percent[index] ? percent(i.percent[index]) : '0%'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}
