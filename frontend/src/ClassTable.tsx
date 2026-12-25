import type { TerrainClass } from './api'
import { ACRES_PER_HECTARE, area, percent } from './format'

interface Props {
  heading: string
  classes: TerrainClass[]
  acres: boolean
}

export function ClassTable({ heading, classes, acres }: Props) {
  const rows = classes.filter((c) => c.percent > 0)
  return (
    <>
      <div className="bar" aria-hidden="true">
        {rows.map((c) => (
          <span key={c.name} style={{ background: c.color, width: `${c.percent}%` }} />
        ))}
      </div>
      <table>
        <thead>
          <tr>
            <th scope="col">{heading}</th>
            <th scope="col" className="n">{acres ? 'Acres' : 'Hectares'}</th>
            <th scope="col" className="n">Share</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <tr key={c.name}>
              <td><i className="swatch" style={{ background: c.color }} />{c.name}</td>
              <td className="n">{area(c.area_ha * (acres ? ACRES_PER_HECTARE : 1))}</td>
              <td className="n">{percent(c.percent)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}
