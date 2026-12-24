import { useState } from 'react'
import type { LandCoverSeries } from './api'
import { percent } from './format'

interface Props {
  result: LandCoverSeries
  year: number
  onYear: (year: number) => void
}

export function TimeChart({ result, year, onYear }: Props) {
  const [detailed, setDetailed] = useState(false)
  const [hover, setHover] = useState<number | null>(null)
  const { years } = result
  const items = detailed ? result.classes : result.groups
  const first = years[0]
  const span = Math.max(1, years[years.length - 1] - first)
  const x = (value: number) => ((value - first) / span) * 100
  const nearest = (value: number) =>
    years.reduce((best, y) => (Math.abs(y - value) < Math.abs(best - value) ? y : best))
  const shown = nearest(hover ?? year)
  const index = years.indexOf(shown)

  const base = years.map(() => 0)
  const shapes = items.map((item) => {
    const lower = years.map((y, i) => `${x(y)},${100 - base[i]}`)
    item.percent.forEach((value, i) => (base[i] += value))
    const upper = years.map((y, i) => `${x(y)},${100 - base[i]}`)
    return { name: item.name, color: item.color, points: [...upper, ...lower.reverse()].join(' ') }
  })

  const pick = (e: React.PointerEvent) => {
    const box = e.currentTarget.getBoundingClientRect()
    return nearest(first + ((e.clientX - box.left) / box.width) * span)
  }
  return (
    <>
      <svg
        className="time-chart"
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        role="img"
        aria-label={`Share of each land cover ${detailed ? 'class' : 'group'} by year`}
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
            <th scope="col">{detailed ? 'Class' : 'Broad group'}</th>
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
      <button type="button" className="link" onClick={() => setDetailed(!detailed)}>
        Show {detailed ? 'broad groups' : 'detailed classes'}
      </button>
    </>
  )
}
