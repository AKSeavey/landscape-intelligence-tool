import { useState } from 'react'
import type { Terrain, TerrainClass, TerrainLayer } from './api'
import { ACRES_PER_HECTARE, area, FEET_PER_METER, percent } from './format'

interface Props {
  result: Terrain
  acres: boolean
  onShow: (layer: TerrainLayer) => void
}

const VIEWS: { id: TerrainLayer; label: string; heading: string }[] = [
  { id: 'slope', label: 'Slope', heading: 'Slope' },
  { id: 'aspect', label: 'Direction', heading: 'Direction the slope faces' },
  { id: 'elevation', label: 'Elevation', heading: 'Elevation' },
]

export function TerrainDetails({ result, acres, onShow }: Props) {
  const [view, setView] = useState(VIEWS[0])
  const { elevation_m: elevation, slope_percent: slope, slope_degrees: degrees } = result
  const low = result.low_slope
  const unit = acres ? 'acres' : 'ha'
  const size = (hectares: number) => area(hectares * (acres ? ACRES_PER_HECTARE : 1))
  const height = (meters: number) =>
    Math.round(meters * (acres ? FEET_PER_METER : 1)).toLocaleString('en-US')
  const length = acres ? 'ft' : 'm'
  const classes: TerrainClass[] = {
    slope: result.slope_classes,
    aspect: result.aspect_classes,
    elevation: result.elevation_bands,
  }[view.id as 'slope']
  const rows = classes.filter((c) => c.percent > 0)
  return (
    <>
      <p>
        Elevation runs from {height(elevation.min)} to {height(elevation.max)} {length}. Half of the
        mapped area slopes <strong>{slope.median.toFixed(1)}%</strong> ({degrees.median.toFixed(1)}°) or
        less, and a tenth is steeper than {slope.p90.toFixed(1)}% ({degrees.p90.toFixed(1)}°).
      </p>
      <div className="views" role="group" aria-label="Terrain table">
        {VIEWS.map((v) => (
          <button
            key={v.id}
            type="button"
            className="secondary"
            aria-pressed={v.id === view.id}
            onClick={() => setView(v)}
          >
            {v.label}
          </button>
        ))}
      </div>
      <div className="bar" aria-hidden="true">
        {rows.map((c) => (
          <span key={c.name} style={{ background: c.color, width: `${c.percent}%` }} />
        ))}
      </div>
      <table>
        <thead>
          <tr>
            <th scope="col">{view.heading}</th>
            <th scope="col" className="n">{acres ? 'Acres' : 'Hectares'}</th>
            <th scope="col" className="n">Share</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <tr key={c.name}>
              <td><i className="swatch" style={{ background: c.color }} />{c.name}</td>
              <td className="n">{size(c.area_ha)}</td>
              <td className="n">{percent(c.percent)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <button type="button" className="link" onClick={() => onShow(view.id)}>
        Show {view.label.toLowerCase()} on map
      </button>
      <h3>Low-slope land</h3>
      <p>
        {size(low.area_ha)} {unit} ({percent(low.percent)}) slopes {low.max_percent}% or less.{' '}
        {low.patch_count === 0
          ? `None of it forms a contiguous area of at least ${size(low.min_patch_ha)} ${unit}.`
          : `${low.patch_count.toLocaleString('en-US')} contiguous ${low.patch_count === 1 ? 'area is' : 'areas are'} at least ${size(low.min_patch_ha)} ${unit}. The largest is ${size(low.largest[0].area_ha)} ${unit}.`}{' '}
        This includes water and land that is already built, and low slope alone does not make land
        suitable for building.
      </p>
      {low.area_ha > 0 && (
        <button type="button" className="link" onClick={() => onShow('low_slope')}>
          Show low-slope land on map
        </button>
      )}
    </>
  )
}
